from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel


class SkillIn(BaseModel):
    engine: Literal["claude", "codex"] = "claude"
    scope: str
    cwd: str | None = None
    name: str
    description: str
    body: str
    original: str | None = None


class AgentDefIn(BaseModel):
    engine: Literal["claude", "codex"] = "claude"
    scope: Literal["user", "project"]
    cwd: str | None = None
    name: str
    description: str
    prompt: str
    fields: dict[str, Any] = {}
    original: str | None = None


class CodexAgentSettingsIn(BaseModel):
    enabled: bool = True
    max_threads: int | None = None
    max_depth: int | None = None
