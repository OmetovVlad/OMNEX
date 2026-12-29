from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException

from app import agent_defs, sessinfo, skills
from app.api.dependencies import ConfigDep, ManagerDep
from app.api.schemas.skills import AgentDefIn, CodexAgentSettingsIn, SkillIn
from app.core.config import Config

router = APIRouter()


def _skill_cwd(cfg: Config, scope: str, cwd: str | None) -> str | None:
    if scope == "project" and (not cwd or not cfg.path_allowed(cwd) or not os.path.isdir(cwd)):
        raise HTTPException(400, "Папка проекта недоступна")
    return cwd


@router.get("/skills")
async def skills_list(
    cfg: ConfigDep, cwd: str | None = None, engine: Literal["claude", "codex"] = "claude"
) -> list[dict]:
    if cwd and not cfg.path_allowed(cwd):
        cwd = None
    return await asyncio.to_thread(skills.list_skills, cwd, engine)


@router.get("/skills/all")
async def skills_all(cfg: ConfigDep, mgr: ManagerDep, engine: Literal["claude", "codex"] = "claude") -> dict:
    """Раздел «Скиллы»: личные, всех известных проектов и организации."""

    def collect() -> dict:
        dirs = [s.cwd for s in sessinfo.list_sessions(None, None) if s.cwd and cfg.path_allowed(s.cwd)]
        dirs += [s["cwd"] for s in mgr.codex.list() if s.get("cwd") and cfg.path_allowed(s["cwd"])]
        dirs += [
            f["path"] for p in mgr.projects.public() for f in p["folders"] if cfg.path_allowed(f["path"])
        ]
        for root in cfg.project_roots:
            r = Path(root)
            if root != "*" and r.is_dir():
                dirs += [str(d) for d in r.iterdir() if d.is_dir() and not d.name.startswith(".")]
        return skills.list_all(dirs, engine)

    return await asyncio.to_thread(collect)


@router.post("/skills")
async def skills_save(cfg: ConfigDep, mgr: ManagerDep, body: SkillIn) -> dict:
    if body.scope not in ("user", "project"):
        raise HTTPException(400, "Неизвестная область скилла")
    try:
        res = await asyncio.to_thread(
            skills.save_skill,
            body.scope,
            _skill_cwd(cfg, body.scope, body.cwd),
            body.name,
            body.description,
            body.body,
            body.original,
            body.engine,
        )
    except KeyError:
        raise HTTPException(404, "Скилл не найден") from None
    except (ValueError, OSError) as e:
        raise HTTPException(400, str(e)) from None
    mgr.reload_all()  # работающие сессии подхватят скилл со следующего сообщения
    return res


@router.delete("/skills/{scope}/{name}")
async def skills_delete(
    cfg: ConfigDep,
    mgr: ManagerDep,
    scope: str,
    name: str,
    cwd: str | None = None,
    engine: Literal["claude", "codex"] = "claude",
) -> dict:
    try:
        await asyncio.to_thread(skills.delete_skill, scope, _skill_cwd(cfg, scope, cwd), name, engine)
    except KeyError:
        raise HTTPException(404, "Скилл не найден") from None
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    mgr.reload_all()
    return {"ok": True}


# ---------- определения агентов: субагенты Claude и роли Codex (agent_defs.py) ----------


@router.get("/agent-defs")
async def agent_defs_list(
    cfg: ConfigDep, cwd: str | None = None, engine: Literal["claude", "codex"] = "claude"
) -> list[dict]:
    if cwd and not cfg.path_allowed(cwd):
        cwd = None
    return await asyncio.to_thread(agent_defs.list_defs, cwd, engine)


@router.get("/agent-defs/all")
async def agent_defs_all(
    cfg: ConfigDep, mgr: ManagerDep, engine: Literal["claude", "codex"] = "claude"
) -> dict:
    """Раздел «Скиллы → Агенты»: личные агенты и агенты всех известных проектов."""

    def collect() -> dict:
        dirs = [s.cwd for s in sessinfo.list_sessions(None, None) if s.cwd and cfg.path_allowed(s.cwd)]
        dirs += [s["cwd"] for s in mgr.codex.list() if s.get("cwd") and cfg.path_allowed(s["cwd"])]
        dirs += [
            f["path"] for p in mgr.projects.public() for f in p["folders"] if cfg.path_allowed(f["path"])
        ]
        for root in cfg.project_roots:
            r = Path(root)
            if root != "*" and r.is_dir():
                dirs += [str(d) for d in r.iterdir() if d.is_dir() and not d.name.startswith(".")]
        return agent_defs.list_all(dirs, engine)

    return await asyncio.to_thread(collect)


@router.get("/agent-defs/codex-settings")
async def agent_defs_codex_settings() -> dict:
    try:
        return await asyncio.to_thread(agent_defs.codex_settings)
    except (ValueError, OSError) as e:
        raise HTTPException(400, str(e)) from None


@router.post("/agent-defs/codex-settings")
async def agent_defs_codex_settings_save(mgr: ManagerDep, body: CodexAgentSettingsIn) -> dict:
    try:
        res = await asyncio.to_thread(
            agent_defs.save_codex_settings, body.enabled, body.max_threads, body.max_depth
        )
    except (ValueError, OSError) as e:
        raise HTTPException(400, str(e)) from None
    mgr.reload_all()
    return res


@router.post("/agent-defs")
async def agent_defs_save(cfg: ConfigDep, mgr: ManagerDep, body: AgentDefIn) -> dict:
    try:
        res = await asyncio.to_thread(
            agent_defs.save,
            body.engine,
            body.scope,
            _skill_cwd(cfg, body.scope, body.cwd),
            body.name,
            body.description,
            body.prompt,
            body.fields,
            body.original,
        )
    except KeyError:
        raise HTTPException(404, "Агент не найден") from None
    except (ValueError, OSError) as e:
        raise HTTPException(400, str(e)) from None
    mgr.reload_all()  # Claude Code и так следит за папками агентов; Codex прочитает роль в новом ходе
    return res


@router.delete("/agent-defs/{scope}/{name}")
async def agent_defs_delete(
    cfg: ConfigDep,
    mgr: ManagerDep,
    scope: Literal["user", "project"],
    name: str,
    cwd: str | None = None,
    engine: Literal["claude", "codex"] = "claude",
) -> dict:
    try:
        await asyncio.to_thread(agent_defs.delete, engine, scope, _skill_cwd(cfg, scope, cwd), name)
    except KeyError:
        raise HTTPException(404, "Агент не найден") from None
    except (ValueError, OSError) as e:
        raise HTTPException(400, str(e)) from None
    mgr.reload_all()
    return {"ok": True}
