from __future__ import annotations

import asyncio
import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path

import claude_agent_sdk as sdk

from app import sessinfo
from app.core.config import Config, norm_path
from app.core.exceptions import AccessDenied, Conflict, IntegrationTimeout, InvalidInput, NotFound
from app.entities.conversation import SessionFolder
from app.limit_waits import MANUAL_NOTE
from app.runner import Manager


def _folder_valid(cfg: Config, folder: str | None) -> bool:
    """Папка чата: разрешена, существует и не служебный каталог OMNEX."""
    if not folder or not cfg.path_allowed(folder) or not os.path.isdir(folder):
        return False
    return not Path(norm_path(folder)).is_relative_to(Path(norm_path(str(cfg.data_dir))))


def _resolve_session_folder(
    cfg: Config, mgr: Manager, chat, body: SessionFolder
) -> tuple[str | None, str | None]:
    """Папка и проект чата после PATCH: не переданные поля остаются как были."""
    fields = body.model_fields_set
    current_project = chat.data.get("projectId") or None
    current_folder = chat.data.get("folder")
    project_id = (body.projectId or None) if "projectId" in fields else current_project
    if "cwd" in fields:
        folder = body.cwd or None
    elif project_id and project_id != current_project:
        folder = mgr.projects.primary_of(project_id)
    elif project_id:
        folder = current_folder or mgr.projects.primary_of(project_id)
    else:
        folder = current_folder
    if project_id:
        if mgr.projects.get(project_id) is None:
            raise InvalidInput("Проект не найден")
        if not folder or not mgr.projects.contains(project_id, folder):
            raise InvalidInput("Папка не входит в проект")
    elif folder is not None and not _folder_valid(cfg, folder):
        raise InvalidInput("Папка не существует или не разрешена")
    return folder, project_id


async def _owned(cfg: Config, sid: str) -> sdk.SDKSessionInfo:
    info = await asyncio.to_thread(sessinfo.get_session_info, sid)
    if info is None or not cfg.path_allowed(info.cwd):
        raise NotFound("Сессия не найдена")
    return info


@dataclass(frozen=True)
class SessionService:
    cfg: Config
    mgr: Manager

    async def new_session(self, cwd: str | None, requested_project: str | None, engine: str) -> dict:
        folder = cwd or None
        project_id = requested_project or None
        if project_id:
            if self.mgr.projects.get(project_id) is None:
                raise InvalidInput("Проект не найден")
            folder = folder or self.mgr.projects.primary_of(project_id)
            if not folder or not self.mgr.projects.contains(project_id, folder):
                raise InvalidInput("Папка не входит в проект")
        elif folder and not _folder_valid(self.cfg, folder):
            raise InvalidInput("Папка не существует или не разрешена")
        else:
            # Проводник, Argus и дополнения передают только папку: чат сразу попадает в её проект.
            project = self.mgr.projects.find_by_folder(folder)
            project_id = project["id"] if project and not project["hidden"] else None
        sid = str(uuid.uuid4())
        chat = self.mgr.conversations.create(sid, folder, engine, project_id=project_id)
        accounts = chat.account_ids()
        return {
            "id": sid,
            "cwd": chat.data["cwd"],
            "folder": chat.data["folder"],
            "projectId": chat.data.get("projectId"),
            "accounts": accounts,
            "profile": accounts["claude"],
            "engine": engine,
        }

    async def session_folder(self, sid: str, body: SessionFolder) -> dict:
        try:
            chat = self.mgr.conversations.get(sid)
        except ValueError:
            raise NotFound("Сессия не найдена") from None
        if chat is None:
            # Нативная сессия Claude/Codex (или старый чат Codex) ещё не общий чат: превращаем её
            # в чат приложения, чтобы у неё появились папка и проект.
            native = (
                self.mgr.codex.exists(sid)
                or await asyncio.to_thread(sessinfo.get_session_info, sid) is not None
            )
            if not native:
                raise NotFound("Сессия не найдена")
            try:
                chat = await self.mgr.conversations.promote(sid, None)
            except ValueError as exc:
                raise InvalidInput(str(exc)) from None
        if chat is None or not self.cfg.path_allowed(chat.data["cwd"]):
            raise NotFound("Сессия не найдена")
        folder, project_id = _resolve_session_folder(self.cfg, self.mgr, chat, body)
        try:
            if chat.items:
                # Смена папки/проекта у непустого чата: воркеры останавливаются, cwd обновляется,
                # Claude получает новую нативную сессию, Codex продолжает тред в новой папке.
                await chat.move(folder, project_id)
            else:
                chat.set_folder(folder, project_id)
        except ValueError as exc:
            raise InvalidInput(str(exc)) from None
        return chat.snapshot()

    async def select_agent(self, sid: str, engine: str, cwd: str | None) -> dict:
        try:
            chat = await self.mgr.conversations.promote(sid, cwd)
            if not self.cfg.path_allowed(chat.data["cwd"]):
                raise ValueError("Папка проекта не разрешена")
            chat.select(engine)
            return chat.snapshot()
        except ValueError as exc:
            raise InvalidInput(str(exc)) from None

    async def session_account(self, sid: str, engine: str, account_id: str) -> dict:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", sid):
            raise NotFound("Сессия не найдена")
        try:
            chat = self.mgr.conversations.get(sid)
            if chat:
                if not self.cfg.path_allowed(chat.data["cwd"]):
                    raise AccessDenied("Папка не разрешена")
            else:
                owner = self.mgr.workers.get(sid)
                is_codex = self.mgr.codex.exists(sid)
                if ("codex" if is_codex else "claude") != engine:
                    raise ValueError("Выберите аккаунт движка этого чата")
                if is_codex:
                    data = await asyncio.to_thread(self.mgr.codex.get, sid)
                    if not data or not self.cfg.path_allowed(data.get("cwd")):
                        raise NotFound("Сессия не найдена")
                elif owner is None:
                    await _owned(self.cfg, sid)
                elif not self.cfg.path_allowed(owner.cwd):
                    raise AccessDenied("Папка не разрешена")
            return self.mgr.set_session_account(sid, engine, account_id)
        except ValueError as exc:
            raise InvalidInput(str(exc)) from None

    async def rename(self, sid: str, title: str) -> dict:
        chat = self.mgr.conversations.get(sid)
        if chat:
            if not self.cfg.path_allowed(chat.data["cwd"]):
                raise NotFound("Чат не найден")
            if chat.title_task is not None:
                chat.title_task.cancel()
            chat.data["title"] = title.strip()[:200]
            chat.data["titleAuto"] = False  # ручное имя не перезаписывается автоназванием
            chat.save()
            self.mgr.publish_all({"type": "sessions_changed"})
            return {"ok": True}
        if self.mgr.codex.exists(sid):
            data = self.mgr.codex.get(sid) or {}
            data["title"] = title.strip()[:200]
            w = self.mgr.workers.get(sid)
            if w is not None and hasattr(w, "data"):
                w.data["title"] = data["title"]
                data = w.data
            self.mgr.codex.save(data)
            self.mgr.publish_all({"type": "sessions_changed"})
            return {"ok": True}
        info = await _owned(self.cfg, sid)
        await asyncio.to_thread(sdk.rename_session, sid, title.strip()[:200], info.cwd)
        self.mgr.publish_all({"type": "sessions_changed"})
        return {"ok": True}

    async def compact_session(self, sid: str) -> dict:
        try:
            await self.mgr.compact(sid)
        except ValueError as e:
            raise InvalidInput(str(e)) from None
        return {"ok": True}

    async def limit_wait_resume(self, sid: str) -> dict:
        """Продолжить, не дожидаясь сброса лимита, — тем агентом и профилем, что выбраны в чате сейчас."""
        try:
            chat = self.mgr.conversations.get(sid)
            await self.mgr.limit_waits.resume(sid, chat.engine if chat else None, MANUAL_NOTE)
        except ValueError as e:
            raise Conflict(str(e)) from None
        return {"ok": True}

    async def limit_wait_cancel(self, sid: str) -> dict:
        """Не продолжать задачу после сброса лимита."""
        self.mgr.limit_waits.cancel(sid)
        return {"ok": True}

    async def session_caps(self, sid: str, cwd: str | None) -> dict:
        """Скиллы, команды, агенты, MCP и контекст — как их видит Claude Code в этой сессии."""
        try:
            return await asyncio.wait_for(self.mgr.capabilities(sid, cwd), 60)
        except ValueError as e:
            raise InvalidInput(str(e)) from None
        except asyncio.TimeoutError:
            raise IntegrationTimeout("Claude Code не ответил за 60 с") from None

    async def delete(self, sid: str) -> dict:
        chat = self.mgr.conversations.get(sid)
        if chat:
            if not self.cfg.path_allowed(chat.data["cwd"]):
                raise NotFound("Чат не найден")
            if chat.busy:
                raise Conflict("Чат сейчас работает")
            # Keep native histories and ownership tombstones so children never reappear in the list.
            chat.discard_recovery()
            chat.data["deleted"] = True
            chat.save()
            self.mgr.limit_waits.cancel(sid)
            self.mgr.publish_all({"type": "sessions_changed"})
            return {"ok": True}
        if self.mgr.codex.exists(sid):
            if sid in self.mgr.workers:
                raise Conflict("Сессия сейчас работает")
            self.mgr.codex.delete(sid)
            self.mgr.limit_waits.cancel(sid)
            self.mgr.publish_all({"type": "sessions_changed"})
            return {"ok": True}
        info = await _owned(self.cfg, sid)
        if sid in self.mgr.workers:
            raise Conflict("Сессия сейчас работает")
        await asyncio.to_thread(sdk.delete_session, sid, info.cwd)
        self.mgr.limit_waits.cancel(sid)
        self.mgr.publish_all({"type": "sessions_changed"})
        return {"ok": True}
