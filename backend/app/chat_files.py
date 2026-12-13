"""Файлы, которые агент присылает в чат: инструмент send_files MCP-сервера webapp_chat.

Файл копируется в data/outbox/<дата>/. В чате остаётся то, что было отправлено, даже если агент
потом изменит или удалит оригинал (скриншот во временной папке, промежуточный рендер и т. п.).
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import shutil
import sys
import tempfile
import uuid
from datetime import date
from pathlib import Path

from .config import Config, norm_path

SERVER = "webapp_chat"
TOOL = "send_files"
MAX_FILES = 10
MAX_BYTES = 50 * 1024 * 1024  # как у загрузок с устройства

IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
               ".webp": "image/webp", ".bmp": "image/bmp"}
VIDEO_TYPES = {".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm", ".mov": "video/quicktime"}
AUDIO_TYPES = {".mp3": "audio/mpeg", ".wav": "audio/wav", ".ogg": "audio/ogg", ".oga": "audio/ogg",
               ".opus": "audio/ogg", ".m4a": "audio/mp4", ".flac": "audio/flac"}


def kind_of(name: str) -> str:
    ext = Path(name).suffix.lower()
    return ("image" if ext in IMAGE_TYPES else "video" if ext in VIDEO_TYPES
            else "audio" if ext in AUDIO_TYPES else "file")


def _inside(path: Path, root: Path) -> bool:
    return Path(norm_path(str(path))).is_relative_to(Path(norm_path(str(root))))


class ChatFiles:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.secret = secrets.token_bytes(32)
        self.root = cfg.data_dir / "outbox"

    def token(self, sid: str) -> str:
        return hmac.new(self.secret, b"chat-files:" + sid.encode("utf-8"), hashlib.sha256).hexdigest()

    def authorized(self, sid: str, header: str) -> bool:
        return hmac.compare_digest(header.encode("utf-8"), f"Bearer {self.token(sid)}".encode("ascii"))

    def mcp_config(self, sid: str) -> dict:
        return {"type": "stdio", "command": sys.executable,
                "args": [str(Path(__file__).with_name("chat_files_mcp.py"))],
                "env": {"WEBAPP_CHAT_URL": f"http://127.0.0.1:{getattr(self.cfg, 'port', 8787)}/api/chat/agent",
                        "WEBAPP_CHAT_TOKEN": self.token(sid), "WEBAPP_CHAT_SID": sid}}

    def contains(self, path: Path) -> bool:
        return _inside(path, self.root)

    def _source(self, raw: object) -> Path:
        if not isinstance(raw, str) or not raw.strip() or len(raw) > 4096:
            raise ValueError("Укажите абсолютный путь к файлу")
        path = Path(raw.strip()).expanduser()
        if not path.is_absolute():
            raise ValueError(f"Нужен абсолютный путь: {raw}")
        if not path.is_file():
            raise ValueError(f"Файл не найден: {raw}")
        # Те же границы, что у проводника, плюс загрузки, уже отправленное и временная папка
        # (туда агенты обычно сохраняют скриншоты и промежуточные картинки).
        extra = (self.root, self.cfg.data_dir / "uploads", Path(tempfile.gettempdir()))
        if not (self.cfg.path_allowed(str(path)) or any(_inside(path, root) for root in extra)):
            raise ValueError(f"Файл вне разрешённых папок: {raw}. Сохраните его в папку проекта и отправьте снова")
        if path.stat().st_size > MAX_BYTES:
            raise ValueError(f"{path.name}: больше 50 МБ")
        return path

    def send(self, paths: object, caption: object = None) -> dict:
        if not isinstance(paths, list) or not paths:
            raise ValueError("Передайте в paths хотя бы один путь к файлу")
        if len(paths) > MAX_FILES:
            raise ValueError(f"Не больше {MAX_FILES} файлов за раз")
        if caption is not None and not isinstance(caption, str):
            raise ValueError("caption должен быть строкой")
        sources = [self._source(raw) for raw in paths]  # сначала проверяем все, потом копируем
        folder = self.root / date.today().isoformat()
        files = []
        for source in sources:
            if self.contains(source):  # повторная отправка уже отправленного файла
                dest = source.resolve()
                name = re.sub(r"^[0-9a-f]{8}-", "", source.name)
            else:
                name = source.name
                safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", name).strip(" .")[:150] or "file"
                folder.mkdir(parents=True, exist_ok=True)
                dest = folder / f"{uuid.uuid4().hex[:8]}-{safe}"
                shutil.copyfile(source, dest)
            files.append({"name": name, "path": str(dest), "size": dest.stat().st_size,
                          "kind": kind_of(name), "source": str(source)})
        result: dict = {"status": "sent", "files": files,
                        "note": "The user now sees these files in the chat. Do not repeat their paths in the reply."}
        if caption and caption.strip():
            result["caption"] = caption.strip()[:2000]
        return result
