from __future__ import annotations

from fastapi import Request
from fastapi.responses import JSONResponse

from app.api.dependencies import origin_ok

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


async def guard(request: Request, call_next):
    if request.method not in SAFE_METHODS and not origin_ok(
        request.app.state.container.cfg, request.headers.get("origin")
    ):
        return JSONResponse({"detail": "Недопустимый Origin"}, status_code=403)
    response = await call_next(request)
    # Неизменяемые файлы (шрифты тем по коммиту) сами задают долгий кеш; всё остальное — no-store.
    response.headers.setdefault("Cache-Control", "no-store")
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response
