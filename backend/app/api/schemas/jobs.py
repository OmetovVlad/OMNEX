from __future__ import annotations

from pydantic import BaseModel


class JobIn(BaseModel):
    name: str | None = None
    prompt: str | None = None
    cwd: str | None = None
    schedule: dict | None = None
    enabled: bool | None = None
    mode: str | None = None
    model: str | None = None
    retry_policy: dict | None = None
    account: str | None = None
