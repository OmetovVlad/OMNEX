import asyncio
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from app import agent_defs, sessinfo, skills
from app.core.config import Config
from app.core.exceptions import InvalidInput, NotFound


def _skill_cwd(cfg: Config, scope: str, cwd: str | None) -> str | None:
    if scope == "project" and (not cwd or not cfg.path_allowed(cwd) or not os.path.isdir(cwd)):
        raise InvalidInput("Папка проекта недоступна")
    return cwd


@dataclass(frozen=True)
class SkillService:
    cfg: Config
    codex_sessions: Callable[[], list[dict]]
    projects: Callable[[], list[dict]]
    reload: Callable[[], None]

    def _all(self, collect: Callable, engine: str) -> dict:
        cfg = self.cfg
        dirs = [s.cwd for s in sessinfo.list_sessions(None, None) if s.cwd and cfg.path_allowed(s.cwd)]
        dirs += [s["cwd"] for s in self.codex_sessions() if s.get("cwd") and cfg.path_allowed(s["cwd"])]
        dirs += [f["path"] for p in self.projects() for f in p["folders"] if cfg.path_allowed(f["path"])]
        for root in cfg.project_roots:
            r = Path(root)
            if root != "*" and r.is_dir():
                dirs += [str(d) for d in r.iterdir() if d.is_dir() and not d.name.startswith(".")]
        return collect(dirs, engine)

    async def skills_list(self, cwd: str | None, engine: str) -> list[dict]:
        if cwd and not self.cfg.path_allowed(cwd):
            cwd = None
        return await asyncio.to_thread(skills.list_skills, cwd, engine)

    async def skills_all(self, engine: str) -> dict:
        """Раздел «Скиллы»: личные, всех известных проектов и организации."""

        return await asyncio.to_thread(self._all, skills.list_all, engine)

    async def skills_save(
        self,
        engine: str,
        scope: str,
        cwd: str | None,
        name: str,
        description: str,
        text: str,
        original: str | None,
    ) -> dict:
        if scope not in ("user", "project"):
            raise InvalidInput("Неизвестная область скилла")
        try:
            res = await asyncio.to_thread(
                skills.save_skill,
                scope,
                _skill_cwd(self.cfg, scope, cwd),
                name,
                description,
                text,
                original,
                engine,
            )
        except KeyError:
            raise NotFound("Скилл не найден") from None
        except (ValueError, OSError) as e:
            raise InvalidInput(str(e)) from None
        self.reload()  # работающие сессии подхватят скилл со следующего сообщения
        return res

    async def skills_delete(self, scope: str, name: str, cwd: str | None, engine: str) -> dict:
        try:
            await asyncio.to_thread(
                skills.delete_skill, scope, _skill_cwd(self.cfg, scope, cwd), name, engine
            )
        except KeyError:
            raise NotFound("Скилл не найден") from None
        except ValueError as e:
            raise InvalidInput(str(e)) from None
        self.reload()
        return {"ok": True}

    async def agent_defs_list(self, cwd: str | None, engine: str) -> list[dict]:
        if cwd and not self.cfg.path_allowed(cwd):
            cwd = None
        return await asyncio.to_thread(agent_defs.list_defs, cwd, engine)

    async def agent_defs_all(self, engine: str) -> dict:
        """Раздел «Скиллы → Агенты»: личные агенты и агенты всех известных проектов."""

        return await asyncio.to_thread(self._all, agent_defs.list_all, engine)

    async def agent_defs_codex_settings(self) -> dict:
        try:
            return await asyncio.to_thread(agent_defs.codex_settings)
        except (ValueError, OSError) as e:
            raise InvalidInput(str(e)) from None

    async def agent_defs_codex_settings_save(
        self, enabled: bool, max_threads: int | None, max_depth: int | None
    ) -> dict:
        try:
            res = await asyncio.to_thread(agent_defs.save_codex_settings, enabled, max_threads, max_depth)
        except (ValueError, OSError) as e:
            raise InvalidInput(str(e)) from None
        self.reload()
        return res

    async def agent_defs_save(
        self,
        engine: str,
        scope: str,
        cwd: str | None,
        name: str,
        description: str,
        prompt: str,
        fields: dict,
        original: str | None,
    ) -> dict:
        try:
            res = await asyncio.to_thread(
                agent_defs.save,
                engine,
                scope,
                _skill_cwd(self.cfg, scope, cwd),
                name,
                description,
                prompt,
                fields,
                original,
            )
        except KeyError:
            raise NotFound("Агент не найден") from None
        except (ValueError, OSError) as e:
            raise InvalidInput(str(e)) from None
        self.reload()  # Claude Code и так следит за папками агентов; Codex прочитает роль в новом ходе
        return res

    async def agent_defs_delete(self, scope: str, name: str, cwd: str | None, engine: str) -> dict:
        try:
            await asyncio.to_thread(agent_defs.delete, engine, scope, _skill_cwd(self.cfg, scope, cwd), name)
        except KeyError:
            raise NotFound("Агент не найден") from None
        except (ValueError, OSError) as e:
            raise InvalidInput(str(e)) from None
        self.reload()
        return {"ok": True}
