from __future__ import annotations

from pydantic import BaseModel


class StorageMove(BaseModel):
    root: str | None = None  # пусто — вернуть папки на прежнее место
