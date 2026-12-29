from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException

from app import filesystem
from app.api.dependencies import ConfigDep
from app.api.schemas.filesystem import MkdirIn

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
    name = body.name.strip()
    if (
        not name
        or any(ch in name for ch in '<>:"/\\|?*')
        or any(ord(ch) < 32 for ch in name)
        or name.endswith((".", " "))
        or name.split(".")[0].upper()
        in {
            "CON",
            "PRN",
            "AUX",
            "NUL",
            *(f"COM{i}" for i in range(1, 10)),
            *(f"LPT{i}" for i in range(1, 10)),
        }
    ):
        raise HTTPException(400, "Недопустимое имя папки")
    parent = await asyncio.to_thread(filesystem.checked_path, cfg, body.path)
    target = parent / name
    if not cfg.path_allowed(str(target)):
        raise HTTPException(403, "Папка недоступна")
    try:
        target.mkdir(parents=False, exist_ok=False)
    except FileExistsError:
        raise HTTPException(409, "Такая папка уже есть") from None
    except OSError as e:
        raise HTTPException(400, f"Не удалось создать папку: {e.strerror or e}") from None
    return {"path": str(target)}
