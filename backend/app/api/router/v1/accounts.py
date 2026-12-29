from __future__ import annotations

import ipaddress

from fastapi import APIRouter, Request

from app.api.dependencies import AccountsDep, client_ip
from app.api.schemas.accounts import (
    AccountCode,
    AccountCreate,
    AccountName,
    AccountSelection,
    ApiAccountCreate,
    ApiManualOnly,
    ApiModelSelection,
)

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


@router.get("/accounts")
async def accounts_list(service: AccountsDep) -> dict:
    return await service.accounts_list()


@router.post("/accounts")
async def accounts_create(service: AccountsDep, body: AccountCreate, request: Request) -> dict:
    return await service.accounts_create(body.engine, body.name, local_login(request))


@router.post("/accounts/api")
async def accounts_create_api(service: AccountsDep, body: ApiAccountCreate) -> dict:
    return await service.accounts_create_api(body.name, body.base_url, body.token)


@router.post("/accounts/{account_id}/models")
async def accounts_refresh_api(service: AccountsDep, account_id: str) -> dict:
    return await service.accounts_refresh_api(account_id)


@router.put("/accounts/{account_id}/models/manual")
async def accounts_set_manual_model(service: AccountsDep, account_id: str, body: ApiModelSelection) -> dict:
    return await service.accounts_set_manual_model(account_id, body.model_id, body.enabled)


@router.put("/accounts/{account_id}/models/manual-only")
async def accounts_set_manual_only(service: AccountsDep, account_id: str, body: ApiManualOnly) -> dict:
    return await service.accounts_set_manual_only(account_id, body.enabled)


@router.post("/accounts/default")
async def account_default(service: AccountsDep, body: AccountSelection) -> dict:
    return await service.account_default(body.engine, body.id)


@router.get("/accounts/{account_id}/login")
async def account_login_status(service: AccountsDep, account_id: str) -> dict:
    return await service.account_login_status(account_id)


@router.post("/accounts/{account_id}/login/code")
async def account_login_code(service: AccountsDep, account_id: str, body: AccountCode) -> dict:
    return await service.account_login_code(account_id, body.code)


@router.delete("/accounts/{account_id}/login")
async def account_login_cancel(service: AccountsDep, account_id: str) -> dict:
    return await service.account_login_cancel(account_id)


@router.post("/accounts/{account_id}/relogin")
async def account_relogin(service: AccountsDep, account_id: str, request: Request) -> dict:
    return await service.account_relogin(account_id, local_login(request))


@router.patch("/accounts/{account_id}")
async def account_rename(service: AccountsDep, account_id: str, body: AccountName) -> dict:
    return await service.account_rename(account_id, body.name)


@router.delete("/accounts/{account_id}")
async def account_delete(service: AccountsDep, account_id: str) -> dict:
    return await service.account_delete(account_id)
