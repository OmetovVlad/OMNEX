from __future__ import annotations

import asyncio
import os
import re
import uuid
from pathlib import Path

import claude_agent_sdk as sdk
from fastapi import APIRouter, HTTPException

from app import sessinfo
from app.api.dependencies import ConfigDep, JobsDep, ManagerDep, ScenariosDep
from app.api.schemas.accounts import AccountSelection
from app.api.schemas.sessions import AgentIn, NewSession, Rename, SessionFolder
from app.core.config import Config, norm_path
from app.limit_waits import MANUAL_NOTE
from app.runner import Manager
from app.webapp_tasks import WebAppTasks

router = APIRouter()


def _session_dict(s: sdk.SDKSessionInfo, running: set[str], accounts: dict) -> dict:
    return {
        "id": s.session_id,
        "title": s.custom_title or s.summary or s.first_prompt or "Без названия",
        "cwd": s.cwd,
        "updated": s.last_modified,
        "created": s.created_at,
        "branch": s.git_branch,
        "running": s.session_id in running,
        "accounts": accounts,
        "profile": accounts["claude"],
        "engine": "claude",
    }


def _listed_workspace(cfg: Config, cwd: str | None) -> bool:
    return cfg.path_allowed(cwd) and not sessinfo.is_internal_workspace(cwd, cfg.data_dir)


def _folder_valid(cfg: Config, folder: str | None) -> bool:
    """Папка чата: разрешена, существует и не служебный каталог OMNEX."""
    if not folder or not cfg.path_allowed(folder) or not os.path.isdir(folder):
        return False
    return not Path(norm_path(folder)).is_relative_to(Path(norm_path(str(cfg.data_dir))))


@router.get("/sessions")
async def sessions(
    cfg: ConfigDep,
    mgr: ManagerDep,
    jobs: JobsDep,
    scenarios: ScenariosDep,
    cwd: str | None = None,
    limit: int | None = None,
    projectId: str | None = None,
) -> list[dict]:
    """Сессии всех движков. projectId=null — только чаты без проекта."""
    if cwd is not None and not cfg.path_allowed(cwd):
        raise HTTPException(403, "Папка не разрешена")
    items = await asyncio.to_thread(sessinfo.list_sessions, cwd, None)
    items = [s for s in items if _listed_workspace(cfg, s.cwd)]
    await asyncio.to_thread(mgr.accounts._scan_desktop)
    running = mgr.running()
    out = [_session_dict(s, running, mgr.account_ids(s.session_id)) for s in items]
    codex_sessions = await asyncio.to_thread(mgr.codex.list)
    for c in codex_sessions:
        if (
            c["empty"]
            or not _listed_workspace(cfg, c["cwd"])
            or (
                cwd is not None
                and os.path.normcase(os.path.normpath(c["cwd"])) != os.path.normcase(os.path.normpath(cwd))
            )
        ):
            continue
        accounts = mgr.account_ids(c["id"])
        out.append(
            {
                "id": c["id"],
                "title": c["title"],
                "cwd": c["cwd"],
                "updated": c["updated"],
                "created": c["created"],
                "branch": None,
                "running": c["id"] in running,
                "accounts": accounts,
                "profile": accounts["claude"],
                "engine": "codex",
            }
        )
    out = [s for s in out if s["id"] not in mgr.conversations.owners]
    out.extend(
        s
        for s in mgr.conversations.session_list()
        if _listed_workspace(cfg, s["cwd"])
        and (
            cwd is None
            or os.path.normcase(os.path.normpath(s["cwd"])) == os.path.normcase(os.path.normpath(cwd))
        )
    )
    # Проект: из данных чата, а для нативных сессий — по папке.
    for s in out:
        if not s.get("projectId"):
            project = mgr.projects.find_by_folder(s.get("folder", s.get("cwd")))
            # Новый чат в папке скрытого проекта остаётся в «Чатах», иначе он пропал бы из панели.
            if project and project["hidden"] and s["id"] in mgr.conversations.chats:
                project = None
            s["projectId"] = project["id"] if project else None
    if projectId is not None:
        wanted = None if projectId in ("null", "none", "") else projectId
        out = [s for s in out if (s.get("projectId") or None) == wanted]
    # Чаты запусков показываются внутри своего задания, а не в общем списке
    links = await asyncio.to_thread(_job_links, jobs, codex_sessions)
    scenario_links = scenarios.session_links()
    for s in out:
        s["job"] = links.get(s["id"])
        s["scenario"] = scenario_links.get(s["id"])
    out.sort(key=lambda s: s["updated"] or 0, reverse=True)
    out = out[:limit]
    background = mgr.background()  # ход кончился, но фоновые субагенты ещё работают
    for s in out:
        s["background"] = s["id"] in background
    children = {s["id"]: mgr.agents.session_children(s["id"]) for s in out}
    native_ids = {child for ids in children.values() for child in ids}
    threads = {c["id"]: c["thread"] for c in codex_sessions if c.get("thread")}
    parents = await mgr.agents.subagent_sessions(native_ids, threads)
    for s in out:
        s["has_subagents"] = any(child in parents for child in children[s["id"]])
    return out


def _job_links(jobs: dict[str, WebAppTasks], codex_sessions: list[dict]) -> dict[str, dict]:
    return {
        **jobs["claude"].run_links(),
        **jobs["codex"].run_links(codex_sessions),
        **jobs["api"].run_links(),
    }


@router.post("/sessions")
async def new_session(cfg: ConfigDep, mgr: ManagerDep, body: NewSession) -> dict:
    folder = body.cwd or None
    project_id = body.projectId or None
    if project_id:
        if mgr.projects.get(project_id) is None:
            raise HTTPException(400, "Проект не найден")
        folder = folder or mgr.projects.primary_of(project_id)
        if not folder or not mgr.projects.contains(project_id, folder):
            raise HTTPException(400, "Папка не входит в проект")
    elif folder and not _folder_valid(cfg, folder):
        raise HTTPException(400, "Папка не существует или не разрешена")
    else:
        # Проводник, Argus и дополнения передают только папку: чат сразу попадает в её проект.
        project = mgr.projects.find_by_folder(folder)
        project_id = project["id"] if project and not project["hidden"] else None
    sid = str(uuid.uuid4())
    chat = mgr.conversations.create(sid, folder, body.engine, project_id=project_id)
    accounts = chat.account_ids()
    return {
        "id": sid,
        "cwd": chat.data["cwd"],
        "folder": chat.data["folder"],
        "projectId": chat.data.get("projectId"),
        "accounts": accounts,
        "profile": accounts["claude"],
        "engine": body.engine,
    }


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
            raise HTTPException(400, "Проект не найден")
        if not folder or not mgr.projects.contains(project_id, folder):
            raise HTTPException(400, "Папка не входит в проект")
    elif folder is not None and not _folder_valid(cfg, folder):
        raise HTTPException(400, "Папка не существует или не разрешена")
    return folder, project_id


@router.patch("/sessions/{sid}/folder")
async def session_folder(cfg: ConfigDep, mgr: ManagerDep, sid: str, body: SessionFolder) -> dict:
    try:
        chat = mgr.conversations.get(sid)
    except ValueError:
        raise HTTPException(404, "Сессия не найдена") from None
    if chat is None:
        # Нативная сессия Claude/Codex (или старый чат Codex) ещё не общий чат: превращаем её
        # в чат приложения, чтобы у неё появились папка и проект.
        native = mgr.codex.exists(sid) or await asyncio.to_thread(sessinfo.get_session_info, sid) is not None
        if not native:
            raise HTTPException(404, "Сессия не найдена")
        try:
            chat = await mgr.conversations.promote(sid, None)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
    if chat is None or not cfg.path_allowed(chat.data["cwd"]):
        raise HTTPException(404, "Сессия не найдена")
    folder, project_id = _resolve_session_folder(cfg, mgr, chat, body)
    try:
        if chat.items:
            # Смена папки/проекта у непустого чата: воркеры останавливаются, cwd обновляется,
            # Claude получает новую нативную сессию, Codex продолжает тред в новой папке.
            await chat.move(folder, project_id)
        else:
            chat.set_folder(folder, project_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return chat.snapshot()


@router.post("/sessions/{sid}/agent")
async def select_agent(cfg: ConfigDep, mgr: ManagerDep, sid: str, body: AgentIn) -> dict:
    try:
        chat = await mgr.conversations.promote(sid, body.cwd)
        if not cfg.path_allowed(chat.data["cwd"]):
            raise ValueError("Папка проекта не разрешена")
        chat.select(body.engine)
        return chat.snapshot()
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


# --- офис агентов ---


@router.post("/sessions/{sid}/account")
async def session_account(cfg: ConfigDep, mgr: ManagerDep, sid: str, body: AccountSelection) -> dict:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", sid):
        raise HTTPException(404, "Сессия не найдена")
    try:
        chat = mgr.conversations.get(sid)
        if chat:
            if not cfg.path_allowed(chat.data["cwd"]):
                raise HTTPException(403, "Папка не разрешена")
        else:
            owner = mgr.workers.get(sid)
            is_codex = mgr.codex.exists(sid)
            if ("codex" if is_codex else "claude") != body.engine:
                raise ValueError("Выберите аккаунт движка этого чата")
            if is_codex:
                data = await asyncio.to_thread(mgr.codex.get, sid)
                if not data or not cfg.path_allowed(data.get("cwd")):
                    raise HTTPException(404, "Сессия не найдена")
            elif owner is None:
                await _owned(cfg, sid)
            elif not cfg.path_allowed(owner.cwd):
                raise HTTPException(403, "Папка не разрешена")
        return mgr.set_session_account(sid, body.engine, body.id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


async def _owned(cfg: Config, sid: str) -> sdk.SDKSessionInfo:
    info = await asyncio.to_thread(sessinfo.get_session_info, sid)
    if info is None or not cfg.path_allowed(info.cwd):
        raise HTTPException(404, "Сессия не найдена")
    return info


@router.patch("/sessions/{sid}")
async def rename(cfg: ConfigDep, mgr: ManagerDep, sid: str, body: Rename) -> dict:
    chat = mgr.conversations.get(sid)
    if chat:
        if not cfg.path_allowed(chat.data["cwd"]):
            raise HTTPException(404, "Чат не найден")
        if chat.title_task is not None:
            chat.title_task.cancel()
        chat.data["title"] = body.title.strip()[:200]
        chat.data["titleAuto"] = False  # ручное имя не перезаписывается автоназванием
        chat.save()
        mgr.publish_all({"type": "sessions_changed"})
        return {"ok": True}
    if mgr.codex.exists(sid):
        data = mgr.codex.get(sid) or {}
        data["title"] = body.title.strip()[:200]
        w = mgr.workers.get(sid)
        if w is not None and hasattr(w, "data"):
            w.data["title"] = data["title"]
            data = w.data
        mgr.codex.save(data)
        mgr.publish_all({"type": "sessions_changed"})
        return {"ok": True}
    info = await _owned(cfg, sid)
    await asyncio.to_thread(sdk.rename_session, sid, body.title.strip()[:200], info.cwd)
    mgr.publish_all({"type": "sessions_changed"})
    return {"ok": True}


@router.post("/sessions/{sid}/compact")
async def compact_session(mgr: ManagerDep, sid: str) -> dict:
    try:
        await mgr.compact(sid)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return {"ok": True}


@router.post("/sessions/{sid}/limit-wait/resume")
async def limit_wait_resume(mgr: ManagerDep, sid: str) -> dict:
    """Продолжить, не дожидаясь сброса лимита, — тем агентом и профилем, что выбраны в чате сейчас."""
    try:
        chat = mgr.conversations.get(sid)
        await mgr.limit_waits.resume(sid, chat.engine if chat else None, MANUAL_NOTE)
    except ValueError as e:
        raise HTTPException(409, str(e)) from None
    return {"ok": True}


@router.delete("/sessions/{sid}/limit-wait")
async def limit_wait_cancel(mgr: ManagerDep, sid: str) -> dict:
    """Не продолжать задачу после сброса лимита."""
    mgr.limit_waits.cancel(sid)
    return {"ok": True}


@router.get("/sessions/{sid}/caps")
async def session_caps(mgr: ManagerDep, sid: str, cwd: str | None = None) -> dict:
    """Скиллы, команды, агенты, MCP и контекст — как их видит Claude Code в этой сессии."""
    try:
        return await asyncio.wait_for(mgr.capabilities(sid, cwd), 60)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    except asyncio.TimeoutError:
        raise HTTPException(504, "Claude Code не ответил за 60 с") from None


# --- исполнители сессии: субагенты, фоновые команды, пробуждения (agents.py) ---


@router.delete("/sessions/{sid}")
async def delete(cfg: ConfigDep, mgr: ManagerDep, sid: str) -> dict:
    chat = mgr.conversations.get(sid)
    if chat:
        if not cfg.path_allowed(chat.data["cwd"]):
            raise HTTPException(404, "Чат не найден")
        if chat.busy:
            raise HTTPException(409, "Чат сейчас работает")
        # Keep native histories and ownership tombstones so children never reappear in the list.
        chat.discard_recovery()
        chat.data["deleted"] = True
        chat.save()
        mgr.limit_waits.cancel(sid)
        mgr.publish_all({"type": "sessions_changed"})
        return {"ok": True}
    if mgr.codex.exists(sid):
        if sid in mgr.workers:
            raise HTTPException(409, "Сессия сейчас работает")
        mgr.codex.delete(sid)
        mgr.limit_waits.cancel(sid)
        mgr.publish_all({"type": "sessions_changed"})
        return {"ok": True}
    info = await _owned(cfg, sid)
    if sid in mgr.workers:
        raise HTTPException(409, "Сессия сейчас работает")
    await asyncio.to_thread(sdk.delete_session, sid, info.cwd)
    mgr.limit_waits.cancel(sid)
    mgr.publish_all({"type": "sessions_changed"})
    return {"ok": True}
