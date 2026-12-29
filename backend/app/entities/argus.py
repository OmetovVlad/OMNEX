from typing import Literal

from pydantic import BaseModel, Field


class SettingsIn(BaseModel):
    enabled: bool | None = None
    mcp: bool | None = None
    autostart: bool | None = None


class InstallIn(BaseModel):
    mode: Literal["portable", "setup"]


class LaunchIn(BaseModel):
    window: bool = False


class StopProcessIn(BaseModel, extra="forbid", strict=True):
    pid: int = Field(gt=4, le=0xFFFFFFFF)
    name: str = Field(min_length=1, max_length=255)
    started: str = Field(pattern=r"^[0-9]{1,20}$")
    confirmed: bool
