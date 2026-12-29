from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, HTTPException, Request, Response

from app import auth
from app.api.dependencies import (
    ConfigDep,
    LimiterDep,
    TerminalDep,
    TotpDep,
    UpdaterDep,
    authed,
    bearer_token,
    client_ip,
    request_token,
)
from app.api.schemas.auth import LoginIn, TelegramIn
from app.updater import build_id

log = logging.getLogger(__name__)
router = APIRouter()


@router.get("/health")
async def health(updater: UpdaterDep) -> dict:
    # build — версия собранного интерфейса: открытая вкладка сравнивает её со своей и перезагружается.
    return {"ok": True, "build": build_id(), "updating": updater.updating}


@router.get("/auth/me")
async def me(cfg: ConfigDep, totp: TotpDep, request: Request) -> dict:
    return {
        "authenticated": authed(cfg, request_token(request)),
        "totp": totp is not None,
        "telegram": bool(cfg.tg_bot_token and cfg.tg_allowed_ids),
    }


@router.post("/auth/login")
async def login(
    cfg: ConfigDep, limiter: LimiterDep, totp: TotpDep, body: LoginIn, request: Request, response: Response
) -> dict:
    ip = client_ip(request)
    if limiter.blocked(ip):
        raise HTTPException(429, "Слишком много попыток, попробуйте позже")
    ok_user = body.username.strip() == cfg.auth_user
    ok_pass = await asyncio.to_thread(auth.verify_password, body.password, cfg.auth_password_hash)
    ok_code = totp.verify(body.code) if (totp and ok_user and ok_pass) else totp is None
    if not (ok_user and ok_pass and ok_code):
        limiter.fail(ip)
        log.warning("Неудачный вход с %s", ip)
        await asyncio.sleep(1)
        raise HTTPException(401, "Неверный логин, пароль или код")
    limiter.success(ip)
    ttl = cfg.session_days * 86400
    response.set_cookie(
        auth.COOKIE_NAME,
        auth.make_token(cfg.secret_key, cfg.auth_user, ttl, mfa=totp is not None),
        max_age=int(ttl),
        httponly=True,
        secure=cfg.cookie_secure,
        samesite="strict",
        path="/",
    )
    log.info("Вход с %s", ip)
    return {"ok": True}


@router.post("/auth/telegram")
async def login_telegram(cfg: ConfigDep, limiter: LimiterDep, body: TelegramIn, request: Request) -> dict:
    ip = client_ip(request)
    if not (cfg.tg_bot_token and cfg.tg_allowed_ids):
        raise HTTPException(404, "Вход через Telegram не настроен")
    if limiter.blocked(ip):
        raise HTTPException(429, "Слишком много попыток, попробуйте позже")
    user = auth.verify_telegram_init_data(body.init_data, cfg.tg_bot_token)
    if not user or user.get("id") not in cfg.tg_allowed_ids:
        limiter.fail(ip)
        log.warning("Отказ во входе через Telegram с %s (id=%s)", ip, (user or {}).get("id"))
        raise HTTPException(403, "Этот Telegram-аккаунт не допущен")
    limiter.success(ip)
    log.info("Вход через Telegram: id=%s", user.get("id"))
    return {"token": auth.make_token(cfg.secret_key, cfg.auth_user, 86400, telegram_id=user["id"])}


@router.post("/auth/logout")
async def logout(terminal: TerminalDep, request: Request, response: Response) -> dict:
    terminal.logout(request.cookies.get(auth.COOKIE_NAME))
    terminal.logout(bearer_token(request))
    response.delete_cookie(auth.COOKIE_NAME, path="/")
    return {"ok": True}


@router.post("/terminal/unlock")
async def terminal_unlock(cfg: ConfigDep, terminal: TerminalDep, request: Request) -> dict:
    origin = request.headers.get("origin")
    if not origin or not origin.startswith("https://") or origin not in cfg.allowed_origins:
        raise HTTPException(403, "Недопустимый Origin")
    token = bearer_token(request)
    if not token or not terminal.telegram_authorized(cfg, token):
        raise HTTPException(401, "Заново откройте Mini App в Telegram")
    if terminal.active:
        raise HTTPException(409, "Терминал уже открыт")
    return {"ticket": terminal.issue_ticket(token, origin)}
