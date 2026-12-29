from fastapi import APIRouter

from app.api.dependencies import PreferencesDep
from app.api.schemas.preferences import Changes

router = APIRouter(prefix="/ui-prefs")


@router.get("")
async def read(service: PreferencesDep) -> dict[str, str | None]:
    return service.public()


@router.patch("")
async def write(service: PreferencesDep, body: Changes) -> dict:
    return {"changed": await service.update(body.values, body.origin)}
