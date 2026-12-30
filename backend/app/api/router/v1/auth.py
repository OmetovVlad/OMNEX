from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response

from app import auth
from app.api.dependencies import (
    AuthDep,
    ConfigDep,
    TerminalDep,
    TotpDep,
    UpdaterDep,
    authed,
    bearer_token,
    client_ip,
    request_token,
)
from app.api.schemas.auth import LoginIn, TelegramIn
from app.services.authentication import chat_cache_scope
from app.services.updater import build_id

router = APIRouter()


@router.get("/health")
async def health(updater: UpdaterDep) -> dict:
    # build — версия собранного интерфейса: открытая вкладка сравнивает её со своей и перезагружается.
    return {"ok": True, "build": build_id(), "updating": updater.updating}


@router.get("/auth/me")
async def me(cfg: ConfigDep, totp: TotpDep, request: Request) -> dict:
    token = request_token(request)
    result = {
        "authenticated": authed(cfg, token),
        "totp": totp is not None,
        "telegram": bool(cfg.tg_bot_token and cfg.tg_allowed_ids),
    }
    if result["authenticated"]:
        # scope выдаём только по уже проверенному токену (authed выше).
        result["chatCacheScope"] = chat_cache_scope(cfg, token)
    return result


@router.post("/auth/login")
async def login(service: AuthDep, body: LoginIn, request: Request, response: Response) -> dict:
    token, ttl = await service.login(client_ip(request), body.username, body.password, body.code)
    response.set_cookie(
        auth.COOKIE_NAME,
        token,
        max_age=ttl,
        httponly=True,
        secure=service.cfg.cookie_secure,
        samesite="strict",
        path="/",
    )
    # Токен только что выдан успешной проверкой — привязка кэша считается по нему.
    return {"ok": True, "chatCacheScope": chat_cache_scope(service.cfg, token)}


@router.post("/auth/telegram")
async def login_telegram(service: AuthDep, body: TelegramIn, request: Request) -> dict:
    token = service.telegram(client_ip(request), body.init_data)
    return {"token": token, "chatCacheScope": chat_cache_scope(service.cfg, token)}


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
