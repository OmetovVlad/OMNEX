from __future__ import annotations

from pydantic import BaseModel


class LimitResetIn(BaseModel):
    account: str | None = None
    grant: str
