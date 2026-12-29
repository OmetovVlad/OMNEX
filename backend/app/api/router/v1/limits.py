from __future__ import annotations

from fastapi import APIRouter

from app.api.dependencies import LimitsDep, ManagerDep
from app.api.schemas.limits import LimitResetIn

router = APIRouter()


@router.get("/activity")
async def activity(mgr: ManagerDep) -> dict:
    """Кто из агентов чем занят: все чаты и аккаунты, субагенты, расход лимита за ход."""
    return mgr.activity.snapshot()


@router.get("/limits/codex")
async def codex_limits(service: LimitsDep, account: str | None = None) -> dict:
    return {"limits": await service.codex_limits(account)}


@router.get("/limits/claude/resets")
async def claude_limit_resets(service: LimitsDep, account: str | None = None) -> dict:
    return {"resets": await service.resets(account)}


@router.post("/limits/claude/resets")
async def use_claude_limit_reset(service: LimitsDep, body: LimitResetIn) -> dict:
    return {"message": await service.use_reset(body.account, body.grant)}
