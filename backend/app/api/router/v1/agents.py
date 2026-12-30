from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, HTTPException

from app import providers
from app.api.dependencies import ConfigDep, ManagerDep
from app.codex import codex_models
from app.delegation import Team as DelegationTeam
from app.runner import Manager
from app.services.model_catalog import FALLBACK_MODELS, cached_models

log = logging.getLogger(__name__)
router = APIRouter()


@router.get("/delegation/team")
async def delegation_team(mgr: ManagerDep, cwd: str) -> DelegationTeam:
    try:
        return mgr.delegation.team(cwd)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.put("/delegation/team")
async def delegation_save_team(mgr: ManagerDep, cwd: str, body: DelegationTeam) -> DelegationTeam:
    try:
        return mgr.delegation.save(cwd, body)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.get("/delegation/models")
async def delegation_models(cfg: ConfigDep, mgr: ManagerDep, account: str) -> list[dict]:
    try:
        selected = mgr.accounts.require(account)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from None
    if selected.engine == "codex":
        return await asyncio.to_thread(codex_models, selected)
    if selected.engine == "claude":
        models = cached_models(cfg)
        return models + [
            row for row in FALLBACK_MODELS if not any(m["value"] == row["value"] for m in models)
        ]
    return providers.model_list(selected)


def _agent_child(mgr: Manager, sid: str, agent_id: str) -> str:
    from app.agents import valid_id

    if not valid_id(sid) or not valid_id(agent_id):
        raise HTTPException(400, "Недопустимый id")
    child = mgr.agents.resolve_child(sid, agent_id)
    if child is None:
        raise HTTPException(404, "Исполнитель не найден")
    return child


@router.get("/sessions/{sid}/agents")
async def session_agents(mgr: ManagerDep, sid: str) -> dict:
    from app.agents import valid_id

    if not valid_id(sid):
        raise HTTPException(400, "Недопустимый id")
    return await mgr.agents.snapshot(sid)


@router.get("/sessions/{sid}/agents/{agent_id}/items")
async def session_agent_items(mgr: ManagerDep, sid: str, agent_id: str) -> dict:
    """Лента субагента: живая из памяти или с диска движка (транскрипт / rollout)."""
    await mgr.agents.snapshot(sid)  # узлы с диска для старых чатов
    child = _agent_child(mgr, sid, agent_id)
    items = await asyncio.to_thread(mgr.agents.items_of, child, agent_id)
    return {"child": child, "agent": mgr.agents.public(mgr.agents.get(child, agent_id)), "items": items}


@router.post("/sessions/{sid}/agents/{agent_id}/stop")
async def session_agent_stop(mgr: ManagerDep, sid: str, agent_id: str) -> dict:
    child = _agent_child(mgr, sid, agent_id)
    try:
        await mgr.agents.stop(child, agent_id)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    except Exception as e:
        log.exception("Остановка исполнителя %s/%s", sid, agent_id)
        raise HTTPException(500, f"Не удалось остановить: {e}") from None
    return {"ok": True}
