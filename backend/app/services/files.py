"""Access checks shared by HTTP downloads and chat attachments."""

import hashlib
import hmac
import json
import re
import time
import uuid
from collections.abc import AsyncIterable, Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from urllib.parse import quote

import anyio

from app import auth
from app.chat_files import AUDIO_TYPES, IMAGE_TYPES, VIDEO_TYPES
from app.core.config import Config
from app.core.exceptions import Expired, InvalidInput, NotFound, SizeExceeded

MAX_UPLOAD = 50 * 1024 * 1024
DL_TTL = 600
FILE_TYPES = {**IMAGE_TYPES, **VIDEO_TYPES, **AUDIO_TYPES}


@dataclass(frozen=True)
class FileService:
    cfg: Config
    is_artifact: Callable[[Path], bool]
    in_chat: Callable[[Path], bool]

    def downloadable(self, path: Path) -> bool:
        resolved = path.resolve()
        return resolved.is_file() and (
            self.cfg.path_allowed(str(resolved))
            or resolved.is_relative_to((self.cfg.data_dir / "uploads").resolve())
            or self.is_artifact(resolved)
            or self.in_chat(resolved)
        )

    async def upload(self, name: str, chunks: AsyncIterable[bytes]) -> dict:
        safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", Path(name).name).strip(" .")[:150] or "file"
        folder = anyio.Path(self.cfg.data_dir / "uploads" / date.today().isoformat())
        await folder.mkdir(parents=True, exist_ok=True)
        # Leave room for the UUID and separator on filesystems with a 255-byte limit.
        disk_name = safe
        if len(safe.encode()) > 222:
            suffix = Path(safe).suffix
            if len(suffix.encode()) > 32:
                suffix = ""
            disk_name = safe.encode()[: 222 - len(suffix.encode())].decode(errors="ignore") + suffix
        dest = folder / f"{uuid.uuid4().hex}-{disk_name}"
        size = 0
        stream = await dest.open("xb")
        try:
            async with stream:
                async for chunk in chunks:
                    size += len(chunk)
                    if size > MAX_UPLOAD:
                        raise SizeExceeded("Файл больше 50 МБ")
                    await stream.write(chunk)
            if not size:
                raise InvalidInput("Пустой файл")
        except BaseException:
            with anyio.CancelScope(shield=True):
                await dest.unlink(missing_ok=True)
            raise
        return {"path": str(dest), "name": safe, "size": size}

    def _signature(self, payload: str) -> str:
        return auth._b64(hmac.new(self.cfg.secret_key, b"dl:" + payload.encode(), hashlib.sha256).digest())

    def download_link(self, path: str) -> dict:
        p = Path(path).expanduser()
        if not self.downloadable(p):
            raise NotFound("Файл не найден или недоступен")
        payload = auth._b64(json.dumps({"p": str(p.resolve()), "e": int(time.time()) + DL_TTL}).encode())
        return {
            "url": f"/api/dl/{payload}.{self._signature(payload)}/{quote(p.name)}",
            "name": p.name,
            "size": p.stat().st_size,
        }

    def resolve_link(self, token: str) -> Path:
        try:
            payload, sig = token.rsplit(".", 1)
            data = json.loads(auth._unb64(payload))
        except ValueError:
            raise NotFound("Ссылка недействительна") from None
        if (
            not hmac.compare_digest(self._signature(payload).encode(), sig.encode())
            or data.get("e", 0) < time.time()
        ):
            raise Expired("Ссылка устарела — запросите файл заново")
        path = Path(data["p"])
        if not self.downloadable(path):
            raise NotFound("Файл не найден")
        return path

    def media(self, path: str) -> tuple[Path, str]:
        p = Path(path).expanduser()
        ctype = FILE_TYPES.get(p.suffix.lower())
        if not ctype or not p.is_file() or not (self.cfg.path_allowed(str(p)) or self.in_chat(p.resolve())):
            raise NotFound("Файл не найден или недоступен")
        return p, ctype
