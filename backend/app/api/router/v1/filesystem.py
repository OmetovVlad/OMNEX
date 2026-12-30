from __future__ import annotations

import asyncio

from fastapi import APIRouter

from app.api.dependencies import ConfigDep
from app.api.schemas.filesystem import MkdirIn
from app.services import filesystem

router = APIRouter()


@router.get("/fs/roots")
async def fs_roots(cfg: ConfigDep) -> dict:
    """Диски и быстрые места для проводника."""
    return await asyncio.to_thread(filesystem.roots, cfg)


@router.get("/fs/list")
async def fs_list(cfg: ConfigDep, path: str, hidden: bool = False) -> dict:
    return await asyncio.to_thread(filesystem.listing, cfg, path, hidden)


@router.get("/fs/resolve")
async def fs_resolve(cfg: ConfigDep, path: str) -> dict:
    return await asyncio.to_thread(filesystem.resolve, cfg, path)


@router.get("/fs/preview")
async def fs_preview(cfg: ConfigDep, path: str) -> dict:
    return await asyncio.to_thread(filesystem.preview, cfg, path)


@router.post("/fs/mkdir")
async def fs_mkdir(cfg: ConfigDep, body: MkdirIn) -> dict:
    return await asyncio.to_thread(filesystem.mkdir, cfg, body.path, body.name)
