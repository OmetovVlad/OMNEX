import threading
import time
from pathlib import Path

from app.infrastructure.json_storage import read_json, save_json


class ApiSessionRepository:
    """История каждого API-агента: сообщения в формате, который уходит провайдеру."""

    def __init__(self, data_dir: Path):
        self.dir = data_dir / "api_sessions"
        self.dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def path(self, sid: str) -> Path:
        return self.dir / f"{sid}.json"

    def exists(self, sid: str) -> bool:
        return self.path(sid).is_file()

    def get(self, sid: str) -> dict | None:
        return read_json(self.path(sid))

    def save(self, data: dict) -> None:
        data["updated"] = int(time.time() * 1000)
        with self._lock:
            save_json(self.path(data["id"]), data, indent=None)

    def create(self, sid: str, cwd: str) -> dict:
        data = {"id": sid, "cwd": cwd, "created": int(time.time() * 1000), "messages": [], "context": None}
        self.save(data)
        return data
