from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException

from app.api.dependencies import ManagerDep
from app.api.schemas.limits import LimitResetIn
from app.limit_resets import ResetError

router = APIRouter()


@router.get("/activity")
async def activity(mgr: ManagerDep) -> dict:
    """Кто из агентов чем занят: все чаты и аккаунты, субагенты, расход лимита за ход."""
    return mgr.activity.snapshot()


# --- аккаунты CLI ---
@router.get("/limits/codex")
async def codex_limits(mgr: ManagerDep, account: str | None = None) -> dict:
    try:
        selected = mgr.accounts.require(account, "codex") if account else mgr.accounts.for_engine("codex")
        await asyncio.to_thread(mgr.accounts.prepare, selected)
        return {"limits": await mgr.codex_limits.get(selected)}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except OSError:
        raise HTTPException(500, "Не удалось прочитать настройки аккаунта") from None


@router.get("/limits/claude/resets")
async def claude_limit_resets(mgr: ManagerDep, account: str | None = None) -> dict:
    """Неиспользованные сбросы лимитов подписки Claude (команда /limit-reset в Claude Code)."""
    try:
        selected = mgr.accounts.require(account, "claude") if account else mgr.accounts.for_engine("claude")
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return {"resets": await mgr.claude_resets.get(selected)}


@router.post("/limits/claude/resets")
async def use_claude_limit_reset(mgr: ManagerDep, body: LimitResetIn) -> dict:
    """Применяет сброс лимитов. Необратимо: вызывается только кнопкой с подтверждением."""
    try:
        selected = (
            mgr.accounts.require(body.account, "claude")
            if body.account
            else mgr.accounts.for_engine("claude")
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    try:
        done = await mgr.claude_resets.use(selected, body.grant)
        mgr.limits_cleared(selected.id, done["cleared"], done["weeklyResetsAt"])
        return {"message": done["message"]}
    except ResetError as exc:
        raise HTTPException(409, str(exc)) from None
    finally:
        mgr.publish_all(
            {"type": "limit_resets", "id": selected.id, "resets": await mgr.claude_resets.get(selected)}
        )
