from __future__ import annotations

import asyncio
from typing import Literal

from fastapi import APIRouter, HTTPException

from app.api.dependencies import JobsDep, ManagerDep
from app.api.schemas.jobs import JobIn
from app.runner import Manager

router = APIRouter()


def _check_job_account(mgr: Manager, account: str | None, engine: str) -> None:
    """Аккаунт задания принадлежит движку; для API-движка нужен хотя бы один провайдер."""
    if account:
        mgr.accounts.require(account, engine)
    elif engine == "api":
        mgr.accounts.for_engine("api")  # понятная ошибка, если провайдеры не добавлены


@router.get("/jobs")
async def jobs_list(jobs: JobsDep, engine: Literal["claude", "codex", "api"] = "claude") -> dict:
    return await asyncio.to_thread(jobs[engine].list)


@router.post("/jobs")
async def jobs_create(
    mgr: ManagerDep, jobs: JobsDep, body: JobIn, engine: Literal["claude", "codex", "api"] = "claude"
) -> dict:
    try:
        _check_job_account(mgr, body.account, engine)
        return {"id": jobs[engine].create(body.model_dump())}
    except (ValueError, RuntimeError) as e:
        raise HTTPException(400, str(e)) from None


@router.patch("/jobs/{job_id}")
async def jobs_update(
    mgr: ManagerDep,
    jobs: JobsDep,
    job_id: str,
    body: JobIn,
    engine: Literal["claude", "codex", "api"] = "claude",
) -> dict:
    try:
        _check_job_account(mgr, body.account, engine)
        data = body.model_dump()
        if "account" not in body.model_fields_set:
            data.pop("account")
        jobs[engine].update(job_id, data)
    except KeyError:
        raise HTTPException(404, "Задание не найдено") from None
    except (ValueError, RuntimeError) as e:
        raise HTTPException(400, str(e)) from None
    return {"ok": True}


@router.delete("/jobs/{job_id}")
async def jobs_delete(
    jobs: JobsDep, job_id: str, engine: Literal["claude", "codex", "api"] = "claude"
) -> dict:
    try:
        jobs[engine].delete(job_id)
    except KeyError:
        raise HTTPException(404, "Задание не найдено") from None
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return {"ok": True}


@router.post("/jobs/{job_id}/run")
async def jobs_run(jobs: JobsDep, job_id: str, engine: Literal["claude", "codex", "api"] = "claude") -> dict:
    """«Запустить сейчас»: тот же запуск, что по расписанию, без сдвига расписания."""
    try:
        return {"sid": await jobs[engine].run(job_id)}
    except KeyError:
        raise HTTPException(404, "Задание не найдено") from None
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
