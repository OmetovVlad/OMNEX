from __future__ import annotations

from pydantic import BaseModel


class LoginIn(BaseModel):
    username: str
    password: str
    code: str = ""


class TelegramIn(BaseModel):
    init_data: str
