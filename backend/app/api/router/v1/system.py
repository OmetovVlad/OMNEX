from __future__ import annotations

import asyncio
import os
import socket
from typing import Literal

from fastapi import APIRouter, HTTPException, Request

from app import auth
from app.api.dependencies import ConfigDep, StorageDep, TerminalDep, UpdaterDep, bearer_token
from app.api.schemas.system import StorageMove
from app.codex import codex_models
from app.codex_app import codex_modes
from app.core.config import PERMISSION_MODES
from app.services.model_catalog import cached_models
from app.services.storage import StorageError
from app.services.updater import UpdateError

router = APIRouter()


@router.get("/update")
async def update_status(updater: UpdaterDep) -> dict:
    return updater.public()


@router.post("/update/check")
async def update_check(updater: UpdaterDep) -> dict:
    return await updater.check(force=True)


@router.post("/update/apply")
async def update_apply(updater: UpdaterDep, target: Literal["omnex", "codex", "claude"] = "omnex") -> dict:
    try:
        await updater.apply(target)
    except UpdateError as e:
        raise HTTPException(409, str(e)) from None
    return updater.public()


# --- хранилище истории чатов: перенос папок CLI на другой диск ---


@router.get("/storage")
async def storage_info(storage: StorageDep) -> dict:
    return await asyncio.to_thread(storage.info)


@router.post("/storage/move")
async def storage_move(storage: StorageDep, body: StorageMove) -> dict:
    try:
        return await storage.start(body.root)
    except (StorageError, OSError) as e:
        raise HTTPException(409, str(e)) from None


# --- проекты и сессии ---
@router.get("/meta")
async def meta(cfg: ConfigDep, terminal: TerminalDep, request: Request) -> dict:
    return {
        "models": cached_models(cfg),
        "codex_models": await asyncio.to_thread(codex_models),
        "efforts": ["low", "medium", "high", "xhigh", "max"],
        "modes": list(PERMISSION_MODES),
        "codex_modes": list(codex_modes()),
        "default_model": cfg.model,
        "default_mode": cfg.permission_mode,
        "roots": list(cfg.project_roots),
        "supports_delegation": True,
        "terminal": not request.headers.get("authorization")
        and terminal.authorized(cfg, request.cookies.get(auth.COOKIE_NAME)),
        "terminal_telegram": terminal.telegram_authorized(cfg, bearer_token(request)),
        # имя рабочего ПК для интерфейса; PC_NAME в .env задаёт понятное имя вместо системного
        "host": os.getenv("PC_NAME", "").strip() or socket.gethostname(),
    }
