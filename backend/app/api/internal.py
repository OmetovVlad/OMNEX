from __future__ import annotations

import asyncio
import hmac

from fastapi import APIRouter, HTTPException, Request

from app.api.dependencies import BrowserDep, ManagerDep
from app.browser import BrowserError
from app.delegation import Call as DelegationCall
from app.team import Call as TeamCall

router = APIRouter()


@router.post("/api/chat/agent")
async def chat_files_agent(mgr: ManagerDep, request: Request) -> dict:
    """Инструмент send_files: агент присылает файлы пользователю в чат (мост chat_files_mcp.py)."""
    body = await request.json()
    sid = body.get("sid") if isinstance(body, dict) else None
    if not isinstance(sid, str) or not mgr.chat_files.authorized(
        sid, request.headers.get("authorization", "")
    ):
        raise HTTPException(401, "Нет доступа к отправке файлов")
    if sid not in mgr.workers:
        raise HTTPException(403, "Нет активной сессии агента")
    try:
        return await asyncio.to_thread(mgr.chat_files.send, body.get("paths"), body.get("caption"))
    except (OSError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from None


@router.post("/api/chats/agent")
async def chat_history_agent(mgr: ManagerDep, request: Request) -> dict:
    """Инструмент chats: история чатов OMNEX по проекту для агента (мост chat_history_mcp.py)."""
    body = await request.json()
    sid = body.get("sid") if isinstance(body, dict) else None
    if not isinstance(sid, str) or not mgr.chat_history.authorized(
        sid, request.headers.get("authorization", "")
    ):
        raise HTTPException(401, "Нет доступа к истории чатов")
    if sid not in mgr.workers:
        raise HTTPException(403, "Нет активной сессии агента")
    args = {key: value for key, value in body.items() if key != "sid"}
    try:
        return await asyncio.to_thread(mgr.chat_history.query, sid, args)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.post("/api/browser/agent")
async def browser_agent(mgr: ManagerDep, browser: BrowserDep, request: Request):
    # A process-local credential is supplied only to the child MCP bridge.
    supplied = request.headers.get("authorization", "")
    if not hmac.compare_digest(supplied, "Bearer " + browser.secret):
        raise HTTPException(401, "Нет доступа к инструменту браузера")
    body = await request.json()
    sid = body.get("sid")
    if not isinstance(sid, str) or not sid or sid not in mgr.workers:
        raise HTTPException(403, "Нет активной сессии агента")
    try:
        return await browser.action(body.get("command") or {}, sid=sid)
    except Exception as exc:
        command = body.get("command") or {}
        context = browser.context_for(sid, command) if command.get("action") == "upload_files" else {}
        return {
            **context,
            "error": str(exc),
            "code": getattr(exc, "code", "browser_error"),
            "status": "not_performed" if isinstance(exc, BrowserError) else "outcome_unknown",
        }


@router.post("/api/delegation/agent")
async def delegation_agent(mgr: ManagerDep, body: DelegationCall, request: Request) -> dict:
    supplied = request.headers.get("authorization", "").encode("utf-8")
    expected = f"Bearer {mgr.delegation.token(body.sid)}".encode("ascii")
    if not hmac.compare_digest(supplied, expected):
        raise HTTPException(401, "Нет доступа к делегированию")
    try:
        return await mgr.delegation.call(body)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.post("/api/team/agent")
async def team_agent(mgr: ManagerDep, body: TeamCall, request: Request) -> dict:
    supplied = request.headers.get("authorization", "").encode("utf-8")
    expected = f"Bearer {mgr.team.token(body.sid)}".encode("ascii")
    if not hmac.compare_digest(supplied, expected):
        raise HTTPException(401, "Нет доступа к поручениям")
    try:
        return await mgr.team.call(body)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
