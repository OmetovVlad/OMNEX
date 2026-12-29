from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
import uuid
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request

from app import auth
from app.api.dependencies import ConfigDep, ManagerDep
from app.chat_files import AUDIO_TYPES, IMAGE_TYPES, VIDEO_TYPES
from app.core.config import Config
from app.runner import Manager

log = logging.getLogger(__name__)
router = APIRouter()
public_router = APIRouter()

MAX_UPLOAD = 50 * 1024 * 1024
DL_TTL = 600


def _downloadable(cfg: Config, mgr: Manager, p: Path) -> bool:
    resolved = p.resolve()
    rp = str(resolved)
    return p.is_file() and (
        cfg.path_allowed(rp)
        or rp.lower().startswith(str((cfg.data_dir / "uploads").resolve()).lower())
        or mgr.delegation.is_artifact(resolved)
        or mgr.chat_files.contains(resolved)
    )


@router.post("/upload")
async def upload(cfg: ConfigDep, request: Request, name: str):
    """Файл для Claude: тело запроса — содержимое файла. Кладём в data/uploads/<дата>/."""
    import re as _re
    from datetime import date

    safe = _re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", Path(name).name).strip(" .")[:150] or "file"
    folder = (cfg.data_dir / "uploads") / date.today().isoformat()
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / f"{uuid.uuid4().hex[:6]}-{safe}"
    size = 0
    try:
        with dest.open("wb") as f:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_UPLOAD:
                    raise HTTPException(413, "Файл больше 50 МБ")
                f.write(chunk)
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    if size == 0:
        dest.unlink(missing_ok=True)
        raise HTTPException(400, "Пустой файл")
    log.info("Загружен файл %s (%d байт)", dest, size)
    return {"path": str(dest), "name": safe, "size": size}


@router.get("/download/link")
async def download_link(cfg: ConfigDep, mgr: ManagerDep, path: str) -> dict:
    """Короткоживущая подписанная ссылка: её можно открыть во внешнем браузере (из Telegram) без входа."""
    p = Path(path).expanduser()
    if not _downloadable(cfg, mgr, p):
        raise HTTPException(404, "Файл не найден или недоступен")
    payload = auth._b64(json.dumps({"p": str(p.resolve()), "e": int(time.time()) + DL_TTL}).encode())
    sig = auth._b64(hmac.new(cfg.secret_key, b"dl:" + payload.encode(), hashlib.sha256).digest())
    return {"url": f"/api/dl/{payload}.{sig}/{quote(p.name)}", "name": p.name, "size": p.stat().st_size}


@public_router.get("/dl/{token}/{filename}")
async def download(cfg: ConfigDep, mgr: ManagerDep, token: str, filename: str):
    from fastapi.responses import FileResponse

    try:
        payload, sig = token.rsplit(".", 1)
        want = auth._b64(hmac.new(cfg.secret_key, b"dl:" + payload.encode(), hashlib.sha256).digest())
        data = json.loads(auth._unb64(payload))
    except ValueError:
        raise HTTPException(404, "Ссылка недействительна") from None
    if not hmac.compare_digest(want, sig) or data.get("e", 0) < time.time():
        raise HTTPException(410, "Ссылка устарела — запросите файл заново")
    p = Path(data["p"])
    if not _downloadable(cfg, mgr, p):
        raise HTTPException(404, "Файл не найден")
    return FileResponse(p, filename=p.name, headers={"Content-Security-Policy": "default-src 'none'"})


FILE_TYPES = {**IMAGE_TYPES, **VIDEO_TYPES, **AUDIO_TYPES}  # что /api/file отдаёт для показа в чате


@router.get("/file")
async def file(cfg: ConfigDep, mgr: ManagerDep, path: str):
    """Картинки, видео и аудио из разрешённых папок и присланного агентом — чтобы показывать их в чате."""
    from fastapi.responses import FileResponse

    p = Path(path).expanduser()
    ctype = FILE_TYPES.get(p.suffix.lower())
    if not ctype or not p.is_file() or not (cfg.path_allowed(str(p)) or mgr.chat_files.contains(p.resolve())):
        raise HTTPException(404, "Файл не найден или недоступен")
    return FileResponse(p, media_type=ctype, headers={"Content-Security-Policy": "default-src 'none'"})
