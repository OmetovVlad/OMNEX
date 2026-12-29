from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class AccountName(BaseModel):
    name: str


class AccountCreate(AccountName):
    engine: Literal["claude", "codex"]


class AccountSelection(BaseModel):
    engine: Literal["claude", "codex", "api"]
    id: str


class AccountCode(BaseModel):
    code: str


class ApiAccountCreate(AccountName):
    base_url: str
    token: str


class ApiModelSelection(BaseModel):
    model_id: str
    enabled: bool


class ApiManualOnly(BaseModel):
    enabled: bool
