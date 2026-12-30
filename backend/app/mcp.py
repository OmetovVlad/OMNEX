"""Compatibility for extensions using the original HTTP validation helper."""

from fastapi import HTTPException

from app.core.exceptions import InvalidInput
from app.entities.mcp import ServerIn
from app.entities.mcp import server_config as validate_config


def server_config(body: ServerIn) -> dict:
    try:
        return validate_config(body)
    except InvalidInput as exc:
        raise HTTPException(400, str(exc)) from None
