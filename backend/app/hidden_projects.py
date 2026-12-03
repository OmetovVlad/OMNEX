"""Проекты, убранные из левой панели.

Папки и чаты не удаляются. Запоминаем только момент удаления: чаты проекта, которые не менялись
после него, в панели не показываются, а новые чаты в той же папке появляются как обычно.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

from .accounts import read_json, save_json

MAX_PATH = 4096


def project_key(path: str | None) -> str:
    """Тот же ключ, по которому панель группирует чаты: путь без учёта регистра, «Без папки» — пустой."""
    return path.lower() if path else ""


class HiddenProjects:
    def __init__(self, data_dir: Path):
        self.path = data_dir / "hidden-projects.json"
        self.lock = threading.Lock()
        raw = read_json(self.path, [])
        self.items: list[dict] = [
            {"path": item.get("path") or None, "at": item["at"]}
            for item in (raw if isinstance(raw, list) else [])
            if isinstance(item, dict) and isinstance(item.get("at"), int)
            and (item.get("path") is None or isinstance(item.get("path"), str))
        ]

    def public(self) -> list[dict]:
        return [dict(item) for item in self.items]

    def set(self, path: str | None, hidden: bool, at: int | None = None) -> list[dict]:
        """at — прежний момент удаления: так «Вернуть» откатывает повторное удаление, а не открывает всё."""
        path = path or None
        if path and len(path) > MAX_PATH:
            raise ValueError("Слишком длинный путь")
        now = int(time.time() * 1000)
        if at is not None and not 0 < at <= now:
            raise ValueError("Неверное время удаления проекта")
        key = project_key(path)
        with self.lock:
            items = [item for item in self.items if project_key(item["path"]) != key]
            if hidden:
                items.append({"path": path, "at": at or now})
            save_json(self.path, items)
            self.items = items
        return self.public()
