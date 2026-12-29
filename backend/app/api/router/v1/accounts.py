from __future__ import annotations

import ipaddress

from fastapi import APIRouter, HTTPException, Request

from app.api.dependencies import ManagerDep, client_ip
from app.api.schemas.accounts import (
    AccountCode,
    AccountCreate,
    AccountName,
    AccountSelection,
    ApiAccountCreate,
    ApiManualOnly,
    ApiModelSelection,
)
from app.runner import Manager

router = APIRouter()


def local_login(request: Request) -> bool:
    host = request.url.hostname
    if host not in ("localhost", "127.0.0.1", "::1"):
        return False
    try:
        return ipaddress.ip_address(client_ip(request)).is_loopback and not request.headers.get(
            "cf-connecting-ip"
        )
    except ValueError:
        return False


def login_job(mgr: Manager, account_id: str):
    job = mgr.accounts.jobs.get(account_id)
    if not job:
        raise HTTPException(404, "Вход для аккаунта не запущен")
    return job


@router.get("/accounts")
async def accounts_list(mgr: ManagerDep) -> dict:
    await mgr.accounts.statuses()
    return mgr.accounts.public()


@router.post("/accounts")
async def accounts_create(mgr: ManagerDep, body: AccountCreate, request: Request) -> dict:
    local = local_login(request)
    try:
        if body.engine == "codex" and local and not mgr.accounts.local_login_available():
            raise ValueError("Уже выполняется вход Codex через браузер. Завершите или отмените его.")
        account = mgr.accounts.create(body.engine, body.name)
        job = mgr.accounts.login(account, local, mgr.publish_all, mgr.accounts_changed)
        mgr.accounts_changed()
        return job.public()
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except OSError:
        raise HTTPException(500, "Не удалось создать папку аккаунта") from None


@router.post("/accounts/api")
async def accounts_create_api(mgr: ManagerDep, body: ApiAccountCreate) -> dict:
    try:
        await mgr.accounts.create_api(body.name, body.base_url, body.token)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    mgr.accounts_changed()
    return mgr.accounts.public()


@router.post("/accounts/{account_id}/models")
async def accounts_refresh_api(mgr: ManagerDep, account_id: str) -> dict:
    """Перечитать список моделей API-провайдера."""
    try:
        await mgr.accounts.refresh_api(account_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    mgr.accounts_changed()
    return mgr.accounts.public()


@router.put("/accounts/{account_id}/models/manual")
async def accounts_set_manual_model(mgr: ManagerDep, account_id: str, body: ApiModelSelection) -> dict:
    try:
        mgr.accounts.set_api_model(account_id, body.model_id, body.enabled)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except OSError:
        raise HTTPException(500, "Не удалось сохранить модель") from None
    mgr.accounts_changed()
    return mgr.accounts.public()


@router.put("/accounts/{account_id}/models/manual-only")
async def accounts_set_manual_only(mgr: ManagerDep, account_id: str, body: ApiManualOnly) -> dict:
    try:
        mgr.accounts.set_api_manual_only(account_id, body.enabled)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except OSError:
        raise HTTPException(500, "Не удалось сохранить настройку") from None
    mgr.accounts_changed()
    return mgr.accounts.public()


@router.post("/accounts/default")
async def account_default(mgr: ManagerDep, body: AccountSelection) -> dict:
    try:
        mgr.accounts.set_default(body.engine, body.id)
        mgr.accounts_changed()
        return mgr.accounts.public()
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.get("/accounts/{account_id}/login")
async def account_login_status(mgr: ManagerDep, account_id: str) -> dict:
    return login_job(mgr, account_id).public()


@router.post("/accounts/{account_id}/login/code")
async def account_login_code(mgr: ManagerDep, account_id: str, body: AccountCode) -> dict:
    job = login_job(mgr, account_id)
    try:
        await job.submit(body.code)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return job.public()


@router.delete("/accounts/{account_id}/login")
async def account_login_cancel(mgr: ManagerDep, account_id: str) -> dict:
    job = login_job(mgr, account_id)
    await job.cancel()
    return job.public()


@router.post("/accounts/{account_id}/relogin")
async def account_relogin(mgr: ManagerDep, account_id: str, request: Request) -> dict:
    try:
        account = mgr.accounts.require(account_id)
        return mgr.accounts.login(
            account, local_login(request), mgr.publish_all, mgr.accounts_changed
        ).public()
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.patch("/accounts/{account_id}")
async def account_rename(mgr: ManagerDep, account_id: str, body: AccountName) -> dict:
    try:
        mgr.accounts.rename(account_id, body.name)
        mgr.accounts_changed()
        return mgr.accounts.public()
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.delete("/accounts/{account_id}")
async def account_delete(mgr: ManagerDep, account_id: str) -> dict:
    try:
        await mgr.delete_account(account_id)
        return mgr.accounts.public()
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except (OSError, TimeoutError):
        raise HTTPException(500, "Не удалось удалить аккаунт. Повторите попытку.") from None
