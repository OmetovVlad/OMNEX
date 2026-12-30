from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException

from app.api.dependencies import ScenariosDep
from app.api.schemas.scenarios import ActionIn, CreateIn, EnabledIn, StartIn
from app.scenarios import model
from app.services import scenarios

router = APIRouter(prefix="/scenarios")


def _bad(exc: Exception) -> HTTPException:
    return HTTPException(400, str(exc))


@router.get("")
async def list_all(eng: ScenariosDep) -> dict:
    return eng.list()


@router.post("")
async def create(eng: ScenariosDep, body: CreateIn) -> dict:
    try:
        return await asyncio.to_thread(eng.create, body.template, body.scenario)
    except model.Invalid as exc:
        raise _bad(exc) from None


@router.get("/linear")
async def linear_status() -> dict:
    return await scenarios.linear_status()


@router.get("/linear/team")
async def linear_team(key: str) -> dict:
    return await scenarios.linear_team(key)


@router.get("/runs/{run_id}")
async def run_get(eng: ScenariosDep, run_id: str) -> dict:
    try:
        return eng.public(eng.run(run_id))
    except KeyError:
        raise HTTPException(404, "Прогон не найден") from None


@router.post("/runs/{run_id}/action")
async def run_action(eng: ScenariosDep, run_id: str, body: ActionIn) -> dict:
    try:
        run = await eng.act(run_id, body.action, body.text)
    except KeyError:
        raise HTTPException(404, "Прогон не найден") from None
    except model.Invalid as exc:
        raise _bad(exc) from None
    await asyncio.sleep(0.15)  # let the driver apply the decision before answering
    return eng.public(run)


@router.delete("/runs/{run_id}")
async def run_delete(eng: ScenariosDep, run_id: str) -> dict:
    try:
        await eng.remove(run_id)
    except KeyError:
        raise HTTPException(404, "Прогон не найден") from None
    except model.Invalid as exc:
        raise _bad(exc) from None
    return {"ok": True}


@router.get("/runs/{run_id}/diff")
async def run_diff(eng: ScenariosDep, run_id: str) -> dict:
    try:
        run = eng.run(run_id)
    except KeyError:
        raise HTTPException(404, "Прогон не найден") from None
    return await scenarios.run_diff(run)


@router.get("/{scenario_id}")
async def get_one(eng: ScenariosDep, scenario_id: str) -> dict:
    try:
        return eng.get(scenario_id)
    except KeyError:
        raise HTTPException(404, "Сценарий не найден") from None


@router.put("/{scenario_id}")
async def update(eng: ScenariosDep, scenario_id: str, body: dict) -> dict:
    try:
        return await asyncio.to_thread(eng.update, scenario_id, body)
    except KeyError:
        raise HTTPException(404, "Сценарий не найден") from None
    except model.Invalid as exc:
        raise _bad(exc) from None


@router.post("/{scenario_id}/enabled")
async def set_enabled(eng: ScenariosDep, scenario_id: str, body: EnabledIn) -> dict:
    try:
        return await asyncio.to_thread(eng.set_enabled, scenario_id, body.enabled)
    except KeyError:
        raise HTTPException(404, "Сценарий не найден") from None
    except model.Invalid as exc:
        raise _bad(exc) from None


@router.delete("/{scenario_id}")
async def delete(eng: ScenariosDep, scenario_id: str) -> dict:
    try:
        await eng.delete(scenario_id)
    except KeyError:
        raise HTTPException(404, "Сценарий не найден") from None
    return {"ok": True}


@router.post("/{scenario_id}/start")
async def start(eng: ScenariosDep, scenario_id: str, body: StartIn) -> dict:
    try:
        run = await eng.start(scenario_id, issue=body.issue, text=body.text)
    except KeyError:
        raise HTTPException(404, "Сценарий не найден") from None
    except model.Invalid as exc:
        raise _bad(exc) from None
    return {"run": run["id"]}
