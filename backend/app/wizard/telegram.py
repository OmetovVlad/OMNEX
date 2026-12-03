"""Telegram-бот: проверка токена, ID пользователя через /start, кнопка Mini App."""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request

from . import ui

TOKEN_RE = re.compile(r"^\d{5,12}:[A-Za-z0-9_-]{30,}$")


class TelegramError(RuntimeError):
    pass


def valid_token(value: str) -> str | None:
    return None if TOKEN_RE.match(value) else "Токен выглядит как 123456789:AA… — скопируйте его из @BotFather целиком"


def api(token: str, method: str, *, http_timeout: float = 20, **params):
    request = urllib.request.Request(f"https://api.telegram.org/bot{token}/{method}",
                                     data=json.dumps(params).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=http_timeout) as response:
            body = json.load(response)
    except urllib.error.HTTPError as exc:
        try:
            body = json.load(exc)
        except ValueError:
            raise TelegramError(f"Telegram ответил {exc.code}") from None
    except OSError as exc:
        raise TelegramError(f"Нет связи с Telegram: {exc}") from None
    if not body.get("ok"):
        raise TelegramError(body.get("description") or "Telegram отклонил запрос")
    return body["result"]


def starters(updates: list[dict]) -> list[dict]:
    """Пользователи, приславшие боту /start в личном чате (без повторов, в порядке появления)."""
    found: dict[int, dict] = {}
    for update in updates:
        message = update.get("message") or {}
        user, chat = message.get("from") or {}, message.get("chat") or {}
        if chat.get("type") == "private" and str(message.get("text", "")).startswith("/start") and user.get("id"):
            found.setdefault(user["id"], user)
    return list(found.values())


def describe(user: dict) -> str:
    name = " ".join(filter(None, (user.get("first_name"), user.get("last_name")))) or "без имени"
    return f"{name}{' (@' + user['username'] + ')' if user.get('username') else ''}, ID {user['id']}"


def wait_for_start(token: str, bot: dict, timeout: float = 300) -> dict | None:
    """Ждёт /start от пользователя и возвращает его данные; None — если не дождались или webhook оставлен."""
    hook = api(token, "getWebhookInfo").get("url")
    if hook:
        ui.warn(f"У бота настроен webhook ({hook}): пока он есть, сообщения не дойдут до мастера.")
        if not ui.confirm("Отключить webhook? Если бот используется где-то ещё, ответьте «н» и введите ID вручную",
                          default=False):
            return None
        api(token, "deleteWebhook")
    offset = 0
    for update in api(token, "getUpdates", offset=-1, limit=1):  # старые сообщения не считаем
        offset = update["update_id"] + 1
    ui.info(f"Откройте в Telegram {ui.bold('https://t.me/' + bot['username'])} и нажмите «Запустить» (или отправьте /start).")
    ui.info(ui.dim("Жду сообщение до 5 минут…"))
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        updates = api(token, "getUpdates", http_timeout=40, offset=offset, timeout=25, allowed_updates=["message"])
        if updates:
            offset = updates[-1]["update_id"] + 1
            found = starters(updates)
            if found:
                api(token, "getUpdates", offset=offset, limit=1)  # подтверждаем полученное
                return found[0]
    return None


def menu_button(url: str) -> dict:
    return {"type": "web_app", "text": "OMNEX", "web_app": {"url": url}}


def setup_menu(token: str, url: str, chat_ids: list[int]) -> None:
    """Кнопка Mini App в меню бота (для всех и персонально) и приветствие с кнопкой."""
    button = menu_button(url)
    api(token, "setChatMenuButton", menu_button=button)
    for chat_id in chat_ids:
        try:
            api(token, "setChatMenuButton", chat_id=chat_id, menu_button=button)
            api(token, "sendMessage", chat_id=chat_id, text="✅ OMNEX подключён. Открывайте кнопкой ниже или из меню бота.",
                reply_markup={"inline_keyboard": [[{"text": "Открыть OMNEX", "web_app": {"url": url}}]]})
        except TelegramError as exc:
            ui.warn(f"Не удалось написать пользователю {chat_id}: {exc}. Он должен сначала нажать /start у бота.")
