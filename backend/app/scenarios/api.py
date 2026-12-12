"""REST API of scenarios. Mounted by main.py with the auth dependency."""
from __future__ import annotations

import asyncio
import os

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from . import gitflow, linear, model

router = APIRouter(prefix="/api/scenarios")
_engine = None


def configure(engine) -> None:
    global _engine
    _engine = engine


def engine():
    if _engine is None:
        raise HTTPException(503, "Сценарии не запущены")
    return _engine


def _bad(exc: Exception) -> HTTPException:
    return HTTPException(400, str(exc))


class CreateIn(BaseModel):
    template: str | None = Field(default=None, max_length=60)
    scenario: dict | None = None


class StartIn(BaseModel):
    issue: str | None = Field(default=None, max_length=100)
    text: str | None = Field(default=None, max_length=20000)


class ActionIn(BaseModel):
    action: str = Field(max_length=30)
    text: str | None = Field(default=None, max_length=40000)


class EnabledIn(BaseModel):
    enabled: bool


@router.get("")
async def list_all() -> dict:
    return engine().list()


@router.post("")
async def create(body: CreateIn) -> dict:
    try:
        return await asyncio.to_thread(engine().create, body.template, body.scenario)
    except model.Invalid as exc:
        raise _bad(exc) from None


@router.get("/linear")
async def linear_status() -> dict:
    if not linear.configured():
        return {"ok": False, "error": "Linear не подключён: установите аддон Linear в Маркетплейсе и укажите ключ API"}
    try:
        viewer, teams = await asyncio.gather(asyncio.to_thread(linear.viewer), asyncio.to_thread(linear.teams))
    except linear.LinearError as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "viewer": {"name": viewer.get("displayName") or viewer.get("name"), "full_name": viewer.get("name")},
            "teams": [{"key": t["key"], "name": t["name"]} for t in teams]}


@router.get("/linear/team")
async def linear_team(key: str) -> dict:
    try:
        meta = await asyncio.to_thread(linear.team_meta, key)
    except linear.LinearError as exc:
        return {"states": [], "labels": [], "error": str(exc)}
    return {"states": [{"name": s["name"], "type": s["type"]} for s in meta["states"]], "labels": meta["labels"]}


@router.get("/runs/{run_id}")
async def run_get(run_id: str) -> dict:
    try:
        return engine().public(engine().run(run_id))
    except KeyError:
        raise HTTPException(404, "Прогон не найден") from None


@router.post("/runs/{run_id}/action")
async def run_action(run_id: str, body: ActionIn) -> dict:
    eng = engine()
    try:
        run = await eng.act(run_id, body.action, body.text)
    except KeyError:
        raise HTTPException(404, "Прогон не найден") from None
    except model.Invalid as exc:
        raise _bad(exc) from None
    await asyncio.sleep(0.15)  # let the driver apply the decision before answering
    return eng.public(run)


@router.delete("/runs/{run_id}")
async def run_delete(run_id: str) -> dict:
    try:
        await engine().remove(run_id)
    except KeyError:
        raise HTTPException(404, "Прогон не найден") from None
    except model.Invalid as exc:
        raise _bad(exc) from None
    return {"ok": True}


@router.get("/runs/{run_id}/diff")
async def run_diff(run_id: str) -> dict:
    try:
        run = engine().run(run_id)
    except KeyError:
        raise HTTPException(404, "Прогон не найден") from None
    base = run.get("base_sha")
    project = run["snapshot"]["project"]
    work = run.get("workspace")
    cwd = work if work and os.path.isdir(work) else project["cwd"]
    if not base or not run.get("branch"):
        return {"base": None, "head": None, "files": [], "patch": "", "truncated": False}

    def collect() -> dict:
        if cwd == project["cwd"]:
            # The worktree is gone: compare the branch itself (it stays in the repository).
            head = gitflow.git(cwd, "rev-parse", f"refs/heads/{run['branch']}", check=False).strip()
            if not head:
                return {"base": base, "head": None, "files": [], "patch": "", "truncated": False}
            files = []
            for line in gitflow.git(cwd, "diff", "--numstat", "-M", f"{base}...{head}").splitlines():
                parts = line.split("\t", 2)
                if len(parts) == 3:
                    files.append({"path": parts[2], "added": int(parts[0]) if parts[0].isdigit() else 0,
                                  "removed": int(parts[1]) if parts[1].isdigit() else 0, "binary": parts[0] == "-"})
            patch = gitflow.git(cwd, "diff", "-M", f"{base}...{head}")
            return {"base": base, "head": head, "files": files, "patch": patch[:600_000], "truncated": len(patch) > 600_000}
        return gitflow.diff(cwd, base)

    try:
        return await asyncio.to_thread(collect)
    except gitflow.GitError as exc:
        raise _bad(exc) from None


@router.get("/{scenario_id}")
async def get_one(scenario_id: str) -> dict:
    try:
        return engine().get(scenario_id)
    except KeyError:
        raise HTTPException(404, "Сценарий не найден") from None


@router.put("/{scenario_id}")
async def update(scenario_id: str, body: dict) -> dict:
    try:
        return await asyncio.to_thread(engine().update, scenario_id, body)
    except KeyError:
        raise HTTPException(404, "Сценарий не найден") from None
    except model.Invalid as exc:
        raise _bad(exc) from None


@router.post("/{scenario_id}/enabled")
async def set_enabled(scenario_id: str, body: EnabledIn) -> dict:
    try:
        return await asyncio.to_thread(engine().set_enabled, scenario_id, body.enabled)
    except KeyError:
        raise HTTPException(404, "Сценарий не найден") from None
    except model.Invalid as exc:
        raise _bad(exc) from None


@router.delete("/{scenario_id}")
async def delete(scenario_id: str) -> dict:
    try:
        await engine().delete(scenario_id)
    except KeyError:
        raise HTTPException(404, "Сценарий не найден") from None
    return {"ok": True}


@router.post("/{scenario_id}/start")
async def start(scenario_id: str, body: StartIn) -> dict:
    try:
        run = await engine().start(scenario_id, issue=body.issue, text=body.text)
    except KeyError:
        raise HTTPException(404, "Сценарий не найден") from None
    except model.Invalid as exc:
        raise _bad(exc) from None
    return {"run": run["id"]}
