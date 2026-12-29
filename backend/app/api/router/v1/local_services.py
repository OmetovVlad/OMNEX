from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException

from app.api.dependencies import ConfigDep
from app.api.schemas.local_services import ServiceStop
from app.services import local_services

router = APIRouter()


@router.get("/services")
async def services_list(cfg: ConfigDep, path: str | None = None) -> dict:
    return await asyncio.to_thread(local_services.services, cfg, path or None)


@router.post("/services/stop")
async def services_stop(cfg: ConfigDep, body: ServiceStop) -> dict:
    if body.container:
        return await asyncio.to_thread(local_services.stop_container, cfg, body.path, body.container)
    if body.pid:
        return await asyncio.to_thread(local_services.stop_process, cfg, body.path, body.pid)
    raise HTTPException(400, "Укажите процесс или контейнер")
