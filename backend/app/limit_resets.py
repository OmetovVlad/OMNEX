"""Сбросы лимитов подписки Claude — те же, что Claude Code предлагает командой /limit-reset.

Сервер отдаёт их в блоке `cedar_ember` ответа /api/oauth/usage и только запросам терминального
Claude Code свежей версии, поэтому запрос подписывается версией CLI, которую запускают чаты.
Эндпоинт быстро отвечает 429, так что ответ кэшируется на несколько минут на аккаунт.

Списание сброса необратимо и повторяет протокол CLI: у попытки есть request_id, и пока её исход неизвестен,
повтор идёт с тем же request_id — сервер не спишет второй сброс.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path
from typing import Callable

from .accounts import Account
from .infrastructure.json_storage import read_json

log = logging.getLogger(__name__)
USAGE_URL = "https://api.anthropic.com/api/oauth/usage?cedar_ember=1&skip_spend=1"
CLAIM_URL = "https://api.anthropic.com/api/organizations/{org}/reset_rate_limits"
CLAIM_TIMEOUT = 30
UNSETTLED_TTL = 600  # с, сколько повторять неподтверждённую попытку с прежним request_id (как в CLI)
GRANT_ID = re.compile(r"[a-z0-9_-]{1,40}")
ORG_ID = re.compile(r"[0-9a-fA-F-]{36}")
RESULTS = ("reset", "already_used", "not_limited", "cooldown", "ineligible", "unavailable")
DONE = {
    "session": "5-часовой лимит сброшен",
    "weekly": "Недельный лимит сброшен",
    "fable": "Расход Fable возвращён в недельный лимит",
    "full": "Лимиты сброшены",
}
TTL = 300  # с, между запросами к серверу для одного аккаунта
NO_TOKEN_TTL = 60  # с, пока CLI не обновит просроченный токен: только чтение файла
VERSION_TTL = 3600  # с, версия CLI меняется лишь при обновлении


class RateLimited(Exception):
    def __init__(self, retry_after: float):
        super().__init__(f"429, повтор через {retry_after:.0f} с")
        self.retry_after = retry_after


class ResetError(Exception):
    """Сброс не применён или не подтверждён; текст — для пользователя."""


def oauth_token(account: Account) -> str | None:
    """Действующий OAuth-токен аккаунта; None, если его нет или CLI ещё не обновил просроченный."""
    if account.engine != "claude":
        return None
    if account.kind == "token":
        return account.token or None
    data = read_json(account.home / ".credentials.json", {})
    oauth = data.get("claudeAiOauth") if isinstance(data, dict) else None
    if not isinstance(oauth, dict) or not isinstance(oauth.get("accessToken"), str):
        return None
    expires = oauth.get("expiresAt")
    if isinstance(expires, (int, float)) and expires / 1000 <= time.time() + 60:
        return None
    return oauth["accessToken"]


def organization(account: Account) -> str | None:
    """Организация, которой принадлежит токен: без неё сброс не применить."""
    if account.engine != "claude" or account.kind == "token":
        return None
    credentials = read_json(account.home / ".credentials.json", {})
    config = read_json((account.home if account.kind == "managed" else Path.home()) / ".claude.json", {})
    for data, key in ((credentials, "claudeAiOauth"), (config, "oauthAccount")):
        block = data.get(key) if isinstance(data, dict) else None
        org = block.get("organizationUuid") if isinstance(block, dict) else None
        if isinstance(org, str) and ORG_ID.fullmatch(org):
            return org
    return None


def _headers(token: str, version: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "anthropic-beta": "oauth-2025-04-20",
            "User-Agent": f"claude-cli/{version} (external, cli)"}


def _kind(grant: dict, clears: list[str]) -> str:
    """Вид сброса — по тем же правилам, что в CLI."""
    if grant.get("gives_back_weekly"):
        return "fable"
    if grant.get("type") in ("session", "weekly", "full"):
        return grant["type"]
    session = "five_hour" in clears
    other = any(key != "five_hour" for key in clears)
    return "session" if session and not other else "weekly" if other and not session else "full"


def _timestamp(value) -> float | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def parse_limit_resets(data: dict) -> dict | None:
    """Блок cedar_ember → неиспользованные сбросы; None, если сбросов нет или аккаунту они не положены."""
    block = data.get("cedar_ember") if isinstance(data, dict) else None
    if not isinstance(block, dict) or not block.get("eligible"):
        return None
    now = time.time()
    grants = []
    for grant in block.get("grants") or []:
        if not isinstance(grant, dict):
            continue
        left = grant.get("resets_left")
        ends = _timestamp(grant.get("ends_at"))
        if not isinstance(left, int) or left <= 0 or grant.get("paused") or (ends is not None and ends <= now):
            continue
        total = grant.get("resets_total")
        clears = [key for key in grant.get("clears") or [] if isinstance(key, str)]
        grants.append({
            "id": str(grant.get("id") or ""),
            "type": _kind(grant, clears),
            "clears": clears,
            "label": str(grant.get("label") or ""),
            "left": left,
            "total": total if isinstance(total, int) and total >= left else left,
            "startsAt": _timestamp(grant.get("starts_at")),
            "endsAt": ends,
            "usableNow": bool(grant.get("usable_now")),
            "requiresLimit": bool(grant.get("use_requires_limit")),
            "unavailable": grant.get("unavailable_reason") if isinstance(grant.get("unavailable_reason"), str) else None,
        })
    if not grants:
        return None
    grants.sort(key=lambda g: g["endsAt"] or float("inf"))
    return {"available": sum(g["left"] for g in grants), "grants": grants,
            "cooldownUntil": _timestamp(block.get("cooldown_until")), "updated": now}


def read_limit_resets(account: Account, version: str) -> dict | None:
    token = oauth_token(account)
    if not token:
        return None
    request = urllib.request.Request(USAGE_URL, headers=_headers(token, version))
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            data = json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            try:
                retry = float(exc.headers.get("Retry-After") or 0)
            except ValueError:
                retry = 0
            raise RateLimited(min(max(retry, 120), 1800)) from None
        if exc.code in (401, 403):
            return None  # токен отозван или без нужных прав — сбросов не видно
        raise
    return parse_limit_resets(data)


def claim_limit_reset(token: str, org: str, version: str, grant_id: str, request_id: str) -> dict:
    """Списывает сброс. result: ответ сервера либо rate_limited, auth_error, error (исход неизвестен)."""
    body = json.dumps({"program": "cedar_ember", "grant_id": grant_id, "request_id": request_id}).encode()
    request = urllib.request.Request(CLAIM_URL.format(org=org), data=body, method="POST",
                                     headers={**_headers(token, version), "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=CLAIM_TIMEOUT) as response:
            data = json.load(response)
    except urllib.error.HTTPError as exc:
        return {"result": {429: "rate_limited", 401: "auth_error", 403: "auth_error"}.get(exc.code, "error")}
    except (OSError, ValueError):
        return {"result": "error"}
    if not isinstance(data, dict) or "result" not in data:
        return {"result": "error"}
    left, cleared = data.get("resets_left"), data.get("cleared")
    return {
        "result": data["result"] if data["result"] in RESULTS else "unavailable",
        "left": left if isinstance(left, int) and left >= 0 else None,
        "cleared": [key for key in cleared if isinstance(key, str)] if isinstance(cleared, list) else [],
        "weeklyResetsAt": _timestamp(data.get("weekly_resets_at")),
    }


class LimitResets:
    """Кэш сбросов по аккаунтам: один запрос к серверу на аккаунт раз в TTL, при 429 — прежний ответ."""

    def __init__(self, version: Callable[[], str]):
        self.read_version = version
        self.version: tuple[float, str | None] = (float("-inf"), None)
        self.locks: dict[str, asyncio.Lock] = {}
        self.values: dict[str, tuple[float, dict | None]] = {}  # аккаунт → (когда повторить, ответ)
        self.unsettled: dict[tuple[str, str], tuple[float, str]] = {}  # (аккаунт, сброс) → (начало, request_id)

    async def cli_version(self) -> str | None:
        checked, value = self.version
        if time.monotonic() - checked >= VERSION_TTL:
            try:
                value, checked = await asyncio.to_thread(self.read_version), time.monotonic()
            except Exception:
                log.warning("Не удалось узнать версию Claude Code для запроса сбросов лимитов")
                value, checked = None, time.monotonic() - VERSION_TTL + NO_TOKEN_TTL  # повторить скоро
            self.version = (checked, value)
        return value

    async def get(self, account: Account) -> dict | None:
        async with self.locks.setdefault(account.id, asyncio.Lock()):
            return await self._get(account)

    async def _get(self, account: Account) -> dict | None:
        due, value = self.values.get(account.id, (float("-inf"), None))
        if time.monotonic() < due:
            return value
        version = await self.cli_version()
        try:
            if not version or not oauth_token(account):
                value, delay = None, NO_TOKEN_TTL
            else:
                value, delay = await asyncio.to_thread(read_limit_resets, account, version), TTL
        except RateLimited as exc:
            delay = exc.retry_after  # прежний ответ остаётся
        except Exception:
            log.warning("Не удалось получить сбросы лимитов Claude для %s", account.id)
            value, delay = None, TTL
        self.values[account.id] = (time.monotonic() + delay, value)
        return value

    async def use(self, account: Account, grant_id: str) -> dict:
        """Применяет сброс: {message, cleared, weeklyResetsAt}. Любой другой исход — ResetError с пояснением."""
        async with self.locks.setdefault(account.id, asyncio.Lock()):
            value = await self._get(account)
            grant = next((g for g in (value or {}).get("grants", []) if g["id"] == grant_id), None)
            if grant is None or not GRANT_ID.fullmatch(grant_id):
                raise ResetError("Этот сброс больше недоступен. Ничего не потрачено.")
            if not grant["usableNow"]:
                raise ResetError("Сейчас этот сброс применить нельзя. Ничего не потрачено.")
            token, org, version = oauth_token(account), organization(account), await self.cli_version()
            if not token or not org or not version:
                raise ResetError("Вход в аккаунт устарел: отправьте в чат любое сообщение или войдите заново "
                                 "и повторите. Ничего не потрачено.")

            key, now = (account.id, grant_id), time.monotonic()
            started, request_id = self.unsettled.get(key, (float("-inf"), ""))
            retry = now - started < UNSETTLED_TTL
            if not retry:
                started, request_id = now, str(uuid.uuid4())
            # Записываем до отправки: если ответ не дойдёт, повтор уйдёт с тем же request_id.
            self.unsettled[key] = (started, request_id)
            answer = await asyncio.to_thread(claim_limit_reset, token, org, version, grant_id, request_id)
            result = answer["result"]
            log.info("Сброс лимитов %s для %s: %s", grant_id, account.id, result)
            settled = ("reset", "already_used", "not_limited", "ineligible")
            if result in settled or (not retry and result in ("cooldown", "rate_limited", "auth_error")):
                self.unsettled.pop(key, None)

            if result in ("reset", "already_used"):
                left = answer.get("left")
                self._set_left(account.id, grant_id, left if left is not None else
                               max(0, grant["left"] - 1) if result == "reset" else 0)
            else:
                self.values[account.id] = (float("-inf"), value)  # перечитать при следующем запросе
            if result == "reset":
                # Сброс Fable лишь возвращает часть недели, поэтому без списка от сервера шкалы не трогаем.
                cleared = answer["cleared"] or ([] if grant["type"] == "fable" else grant["clears"])
                return {"message": DONE[grant["type"]], "cleared": cleared, "weeklyResetsAt": answer["weeklyResetsAt"]}
            raise ResetError(self._refusal(result, retry))

    def _set_left(self, account_id: str, grant_id: str, left: int) -> None:
        value = self.values[account_id][1] or {"grants": []}
        grants = [{**g, "left": left} if g["id"] == grant_id else g for g in value["grants"]]
        grants = [g for g in grants if g["left"] > 0]
        value = {**value, "grants": grants, "available": sum(g["left"] for g in grants)} if grants else None
        self.values[account_id] = (time.monotonic() + NO_TOKEN_TTL, value)

    @staticmethod
    def _refusal(result: str, retry: bool) -> str:
        if result == "already_used":
            return "Прошлая попытка всё-таки сработала: сброс уже применён." if retry else \
                "Этот сброс уже был использован раньше."
        if result == "not_limited":
            return "Сброс работает только при исчерпанном лимите, а сейчас он не исчерпан." + \
                ("" if retry else " Ничего не потрачено.")
        if result == "ineligible":
            return "Этот сброс больше недоступен." + (" Возможно, прошлая попытка сработала — проверьте лимиты."
                                                     if retry else " Ничего не потрачено.")
        if result == "cooldown":
            return "Прошлая попытка ещё может применяться. Проверьте лимиты через минуту." if retry else \
                "На аккаунте только что запущен другой сброс. Этот не потрачен, повторите через минуту."
        if result == "auth_error":
            return "Не удалось сбросить лимиты с этим входом. Войдите в аккаунт заново и повторите."
        if result == "rate_limited" and not retry:
            return "Сервер просит подождать. Ничего не потрачено, повторите через минуту."
        return "Не удалось подтвердить сброс. Проверьте лимиты через минуту; если они не обнулились, нажмите ещё раз — " \
               "второй сброс не спишется."

    def invalidate(self, account_id: str) -> None:
        self.values.pop(account_id, None)
