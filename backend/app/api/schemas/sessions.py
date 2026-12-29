from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class NewSession(BaseModel):
    cwd: str | None = None
    engine: Literal["claude", "codex", "api"] = "claude"
    projectId: str | None = None


class SessionFolder(BaseModel):
    cwd: str | None = None
    projectId: str | None = None


class AgentIn(BaseModel):
    engine: Literal["claude", "codex", "api"]
    cwd: str | None = None


class Rename(BaseModel):
    title: str
