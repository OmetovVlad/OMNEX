from __future__ import annotations

import asyncio
import logging
import re
import uuid
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app import auth
from app.api.dependencies import (
    BrowserDep,
    ConfigDep,
    FilesDep,
    ManagerDep,
    PreferencesDep,
    TerminalDep,
    UpdaterDep,
    authed,
    origin_ok,
)
from app.browser import BrowserError
from app.runner import Conn, Manager
from app.services import attachments
from app.services.files import FileService
from app.services.updater import build_id

log = logging.getLogger(__name__)
router = APIRouter()


@router.websocket("/api/browser/ws")
async def browser_ws(cfg: ConfigDep, browser: BrowserDep, websocket: WebSocket):
    if not origin_ok(cfg, websocket.headers.get("origin")):
        await websocket.close(code=4403)
        return
    await websocket.accept()
    sender = None
    viewer = uuid.uuid4().hex
    try:
        # Always consume the auth handshake, including cookie-authenticated clients.
        first = await asyncio.wait_for(websocket.receive_json(), 10)
        if first.get("op") != "auth" or not (
            authed(cfg, first.get("token")) or authed(cfg, websocket.cookies.get(auth.COOKIE_NAME))
        ):
            await websocket.close(code=4401)
            return
        try:
            queue = await browser.subscribe(viewer, first.get("lane"))
        except BrowserError as exc:
            if exc.code != "windows_full":
                raise
            await websocket.send_json({"type": "error", "text": str(exc), "code": exc.code})
            await websocket.close(code=4409)  # the panel shows the reason instead of reconnecting
            return

        async def pump():
            while True:
                await websocket.send_json(await queue.get())

        sender = asyncio.create_task(pump())
        while True:
            data = await websocket.receive_json()
            try:
                if data.get("op") == "control":
                    await browser.control(viewer, data.get("take") is True)
                elif data.get("op") == "activity":
                    await browser.activity(viewer)
                elif data.get("op") == "action":
                    await browser.action(data.get("command") or {}, viewer=viewer)
                elif data.get("op") == "ping":
                    browser._put(queue, {"type": "pong"})
                else:
                    raise ValueError("Неизвестная команда")
                browser._put(queue, {"type": "ack", "req": data.get("req")})
            except Exception as exc:
                browser._put(queue, {"type": "error", "text": str(exc), "req": data.get("req")})
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        try:
            await websocket.send_json({"type": "error", "text": str(exc)})
            await websocket.close(code=1011)
        except Exception:
            pass
    finally:
        if sender:
            sender.cancel()
            await asyncio.gather(sender, return_exceptions=True)
        await browser.unsubscribe(viewer)


@router.websocket("/api/terminal/ws")
async def terminal_ws(cfg: ConfigDep, terminal: TerminalDep, websocket: WebSocket) -> None:
    await terminal.connect(websocket, cfg)


@router.websocket("/api/terminal/telegram/ws")
async def terminal_telegram_ws(cfg: ConfigDep, terminal: TerminalDep, websocket: WebSocket) -> None:
    await terminal.connect(websocket, cfg, telegram=True)


# --- WebSocket ---
@router.websocket("/api/ws")
async def ws(
    file_service: FilesDep,
    preferences: PreferencesDep,
    cfg: ConfigDep,
    mgr: ManagerDep,
    updater: UpdaterDep,
    websocket: WebSocket,
) -> None:
    if not origin_ok(cfg, websocket.headers.get("origin")):
        await websocket.close(code=4401)
        return
    await websocket.accept()
    if not authed(cfg, websocket.cookies.get(auth.COOKIE_NAME)):
        # Mini App: токен первым сообщением (не в URL, чтобы не попадал в логи)
        try:
            first = await asyncio.wait_for(websocket.receive_json(), 10)
        except Exception:
            first = {}
        if first.get("op") != "auth" or not authed(cfg, first.get("token")):
            await websocket.close(code=4401)
            return
    conn = Conn()
    mgr.connect(conn)

    async def pump() -> None:
        while True:
            await websocket.send_json(await conn.queue.get())

    sender = asyncio.create_task(pump())
    try:
        conn.queue.put_nowait(
            {
                "type": "hello",
                "running": sorted(mgr.running()),
                "limits": mgr.limits_by,
                "limitWaits": mgr.limit_waits.items,
                "accountLogins": [job.public() for job in mgr.accounts.jobs.values()],
                "projects": mgr.projects.public(),
                "uiPrefs": preferences.public(),
                "build": build_id(),
                **mgr.accounts.public(),
            }
        )
        conn.queue.put_nowait(updater.public())
        updater.check_on_open()
        while True:
            data = await websocket.receive_json()
            try:
                await handle(file_service, mgr, conn, data)
            except (ValueError, KeyError, TypeError) as e:
                conn.queue.put_nowait({"type": "error", "text": str(e), "req": data.get("req")})
    except WebSocketDisconnect:
        pass
    except Exception:
        log.exception("WebSocket")
    finally:
        sender.cancel()
        mgr.disconnect(conn)


async def handle(file_service: FileService, mgr: Manager, conn: Conn, data: dict[str, Any]) -> None:
    op = data.get("op")
    sid = data.get("sid")
    if op == "ping":
        conn.queue.put_nowait({"type": "pong"})
        return
    if op == "auth":  # уже авторизован cookie — повторный токен не нужен
        return
    if not isinstance(sid, str) or not sid:
        raise ValueError("Не указана сессия")
    if op == "subscribe":
        cache = data.get("cache")
        if isinstance(cache, dict):
            await mgr.subscribe(conn, sid, data.get("cwd"), cache=cache)
        else:  # старый клиент или кривой ввод — обычная подписка без версий
            await mgr.subscribe(conn, sid, data.get("cwd"))
    elif op == "unsubscribe":
        mgr.unsubscribe(conn, sid)
    elif op == "chat_media":
        key = data.get("key")
        conn.queue.put_nowait({"type": "chat_media", "sid": sid, "key": key, "src": mgr.chat_media(conn, sid, key)})
    elif op == "send":
        text = str(data.get("text", "")).strip()
        images = attachments.images(data.get("images"))
        raw_files = data.get("files")
        files = await asyncio.to_thread(attachments.files, file_service, raw_files) if raw_files else []
        if not text and not images and not files:
            raise ValueError("Пустое сообщение")
        engine = data.get("engine")
        if engine is not None and engine not in ("claude", "codex", "api"):
            raise ValueError("Неизвестный агент")
        raw_mentions = data.get("skillMentions")
        skill_mentions = None
        if isinstance(raw_mentions, list):
            skill_mentions = list(
                dict.fromkeys(
                    name for name in raw_mentions if isinstance(name, str) and re.fullmatch(r"[\w-]+", name)
                )
            )
        await mgr.send(
            sid, text, data.get("cwd"), images, files, engine=engine, skill_mentions=skill_mentions
        )
    elif op == "stop":
        await mgr.stop(sid)
    elif op == "queue_cancel":
        item_id = data.get("id")
        if not isinstance(item_id, str) or not item_id:
            raise ValueError("Не указано сообщение")
        if not mgr.cancel_queued(sid, item_id):
            raise ValueError("Сообщение уже не в очереди")
    elif op == "queue_send_now":
        item_id = data.get("id")
        if not isinstance(item_id, str) or not item_id:
            raise ValueError("Не указано сообщение")
        if not await mgr.send_queued_now(sid, item_id):
            raise ValueError("Сообщение уже не в очереди")
    elif op == "permission":
        choice = data.get("choice")
        if choice not in ("allow", "always", "deny"):
            raise ValueError("Неизвестный ответ")
        if not mgr.resolve(sid, data["token"], choice, data.get("message"), data.get("updated_input")):
            raise ValueError("Запрос разрешения уже неактуален")
    elif op == "prefs":
        await mgr.set_prefs(
            sid, data.get("model"), data.get("mode"), data.get("effort"), data.get("orchestrator")
        )
    else:
        raise ValueError(f"Неизвестная операция: {op}")
