from __future__ import annotations

from typing import Literal

from fastapi import APIRouter

from app.api.dependencies import SkillsDep
from app.api.schemas.skills import AgentDefIn, CodexAgentSettingsIn, SkillIn

router = APIRouter()


@router.get("/skills")
async def skills_list(
    service: SkillsDep, cwd: str | None = None, engine: Literal["claude", "codex"] = "claude"
) -> list[dict]:
    return await service.skills_list(cwd, engine)


@router.get("/skills/all")
async def skills_all(service: SkillsDep, engine: Literal["claude", "codex"] = "claude") -> dict:
    return await service.skills_all(engine)


@router.post("/skills")
async def skills_save(service: SkillsDep, body: SkillIn) -> dict:
    return await service.skills_save(
        body.engine, body.scope, body.cwd, body.name, body.description, body.body, body.original
    )


@router.delete("/skills/{scope}/{name}")
async def skills_delete(
    service: SkillsDep,
    scope: str,
    name: str,
    cwd: str | None = None,
    engine: Literal["claude", "codex"] = "claude",
) -> dict:
    return await service.skills_delete(scope, name, cwd, engine)


@router.get("/agent-defs")
async def agent_defs_list(
    service: SkillsDep, cwd: str | None = None, engine: Literal["claude", "codex"] = "claude"
) -> list[dict]:
    return await service.agent_defs_list(cwd, engine)


@router.get("/agent-defs/all")
async def agent_defs_all(service: SkillsDep, engine: Literal["claude", "codex"] = "claude") -> dict:
    return await service.agent_defs_all(engine)


@router.get("/agent-defs/codex-settings")
async def agent_defs_codex_settings(service: SkillsDep) -> dict:
    return await service.agent_defs_codex_settings()


@router.post("/agent-defs/codex-settings")
async def agent_defs_codex_settings_save(service: SkillsDep, body: CodexAgentSettingsIn) -> dict:
    return await service.agent_defs_codex_settings_save(body.enabled, body.max_threads, body.max_depth)


@router.post("/agent-defs")
async def agent_defs_save(service: SkillsDep, body: AgentDefIn) -> dict:
    return await service.agent_defs_save(
        body.engine,
        body.scope,
        body.cwd,
        body.name,
        body.description,
        body.prompt,
        body.fields,
        body.original,
    )


@router.delete("/agent-defs/{scope}/{name}")
async def agent_defs_delete(
    service: SkillsDep,
    scope: Literal["user", "project"],
    name: str,
    cwd: str | None = None,
    engine: Literal["claude", "codex"] = "claude",
) -> dict:
    return await service.agent_defs_delete(scope, name, cwd, engine)
