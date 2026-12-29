from __future__ import annotations

import asyncio
import base64
import logging
import re
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app import auth, ui_prefs
from app.api.dependencies import (
    BrowserDep,
    ConfigDep,
    ManagerDep,
    TerminalDep,
    UpdaterDep,
    authed,
    origin_ok,
)
from app.api.router.v1.files import _downloadable
from app.browser import BrowserError
from app.core.config import Config
from app.runner import Conn, Manager
from app.updater import build_id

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
async def ws(cfg: ConfigDep, mgr: ManagerDep, updater: UpdaterDep, websocket: WebSocket) -> None:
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
                "uiPrefs": ui_prefs.public(),
                "build": build_id(),
                **mgr.accounts.public(),
            }
        )
        conn.queue.put_nowait(updater.public())
        updater.check_on_open()
        while True:
            data = await websocket.receive_json()
            try:
                await handle(cfg, mgr, conn, data)
            except (ValueError, KeyError, TypeError) as e:
                conn.queue.put_nowait({"type": "error", "text": str(e), "req": data.get("req")})
    except WebSocketDisconnect:
        pass
    except Exception:
        log.exception("WebSocket")
    finally:
        sender.cancel()
        mgr.disconnect(conn)


MEDIA_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}


def _images(raw: Any) -> list[dict]:
    """Проверка вложений: до 10 картинок, до 20 МБ в сумме, только base64 разрешённых типов."""
    if not raw:
        return []
    if not isinstance(raw, list) or len(raw) > 10:
        raise ValueError("Не больше 10 картинок за раз")
    out, total = [], 0
    for im in raw:
        mt, b64 = im.get("media_type"), im.get("data")
        if mt not in MEDIA_TYPES or not isinstance(b64, str) or not b64:
            raise ValueError("Неподдерживаемый формат картинки")
        total += len(b64)
        if total > 20_000_000:
            raise ValueError("Картинки слишком большие")
        try:
            base64.b64decode(b64[:4096] + "=" * (-len(b64[:4096]) % 4), validate=True)
        except ValueError:
            raise ValueError("Повреждённая картинка") from None
        out.append({"media_type": mt, "data": b64})
    return out


def _files(cfg: Config, mgr: Manager, raw: Any) -> list[dict]:
    """Вложения: загруженные с устройства (data/uploads) или выбранные в проводнике файлы на ПК."""
    if not raw:
        return []
    if not isinstance(raw, list) or len(raw) > 20:
        raise ValueError("Не больше 20 файлов за раз")
    out = []
    for f in raw:
        p = Path(str(f.get("path", "")))
        if not p.is_file() or not _downloadable(cfg, mgr, p):
            raise ValueError(f"Файл не найден: {p.name or p}")
        out.append({"path": str(p), "name": str(f.get("name") or p.name)[:150], "size": p.stat().st_size})
    return out


async def handle(cfg: Config, mgr: Manager, conn: Conn, data: dict[str, Any]) -> None:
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
        await mgr.subscribe(conn, sid, data.get("cwd"))
    elif op == "unsubscribe":
        mgr.unsubscribe(conn, sid)
    elif op == "send":
        text = str(data.get("text", "")).strip()
        images = _images(data.get("images"))
        files = _files(cfg, mgr, data.get("files"))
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
        await mgr.set_prefs(sid, data.get("model"), data.get("mode"), data.get("effort"))
    else:
        raise ValueError(f"Неизвестная операция: {op}")
