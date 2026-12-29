from __future__ import annotations

from pydantic import BaseModel


class MkdirIn(BaseModel):
    path: str
    name: str
