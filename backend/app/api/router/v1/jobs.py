from typing import Literal

from fastapi import APIRouter

from app.api.dependencies import JobServiceDep
from app.api.schemas.jobs import JobIn

router = APIRouter()
Engine = Literal["claude", "codex", "api"]


@router.get("/jobs")
async def jobs_list(service: JobServiceDep, engine: Engine = "claude") -> dict:
    return await service.list_jobs(engine)


@router.post("/jobs")
async def jobs_create(service: JobServiceDep, body: JobIn, engine: Engine = "claude") -> dict:
    return {"id": service.create(engine, body.model_dump())}


@router.patch("/jobs/{job_id}")
async def jobs_update(service: JobServiceDep, job_id: str, body: JobIn, engine: Engine = "claude") -> dict:
    data = body.model_dump()
    if "account" not in body.model_fields_set:
        data.pop("account")
    service.update(engine, job_id, data)
    return {"ok": True}


@router.delete("/jobs/{job_id}")
async def jobs_delete(service: JobServiceDep, job_id: str, engine: Engine = "claude") -> dict:
    service.delete(engine, job_id)
    return {"ok": True}


@router.post("/jobs/{job_id}/run")
async def jobs_run(service: JobServiceDep, job_id: str, engine: Engine = "claude") -> dict:
    return {"sid": await service.run(engine, job_id)}
