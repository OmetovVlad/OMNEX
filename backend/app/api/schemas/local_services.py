from __future__ import annotations

from pydantic import BaseModel


class ServiceStop(BaseModel):
    path: str | None = None
    pid: int | None = None
    container: str | None = None
