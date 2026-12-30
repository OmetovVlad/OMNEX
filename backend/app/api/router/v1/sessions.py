from __future__ import annotations

from fastapi import APIRouter

from app.api.dependencies import SessionQueryDep, SessionsDep
from app.api.schemas.accounts import AccountSelection
from app.api.schemas.sessions import AgentIn, NewSession, Rename, SessionFolder

router = APIRouter()


@router.get("/sessions")
async def sessions(
    service: SessionQueryDep,
    cwd: str | None = None,
    limit: int | None = None,
    projectId: str | None = None,
) -> list[dict]:
    return await service.list_sessions(cwd, limit, projectId)


@router.post("/sessions")
async def new_session(service: SessionsDep, body: NewSession) -> dict:
    return await service.new_session(body.cwd, body.projectId, body.engine)


@router.patch("/sessions/{sid}/folder")
async def session_folder(service: SessionsDep, sid: str, body: SessionFolder) -> dict:
    return await service.session_folder(sid, body)


@router.post("/sessions/{sid}/agent")
async def select_agent(service: SessionsDep, sid: str, body: AgentIn) -> dict:
    return await service.select_agent(sid, body.engine, body.cwd)


@router.post("/sessions/{sid}/account")
async def session_account(service: SessionsDep, sid: str, body: AccountSelection) -> dict:
    return await service.session_account(sid, body.engine, body.id)


@router.patch("/sessions/{sid}")
async def rename(service: SessionsDep, sid: str, body: Rename) -> dict:
    return await service.rename(sid, body.title)


@router.post("/sessions/{sid}/compact")
async def compact_session(service: SessionsDep, sid: str) -> dict:
    return await service.compact_session(sid)


@router.post("/sessions/{sid}/limit-wait/resume")
async def limit_wait_resume(service: SessionsDep, sid: str) -> dict:
    return await service.limit_wait_resume(sid)


@router.delete("/sessions/{sid}/limit-wait")
async def limit_wait_cancel(service: SessionsDep, sid: str) -> dict:
    return await service.limit_wait_cancel(sid)


@router.get("/sessions/{sid}/caps")
async def session_caps(service: SessionsDep, sid: str, cwd: str | None = None) -> dict:
    return await service.session_caps(sid, cwd)


@router.delete("/sessions/{sid}")
async def delete(service: SessionsDep, sid: str) -> dict:
    return await service.delete(sid)
