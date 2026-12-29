"""FastAPI entry point. Runtime resources are created at startup."""

import logging
import os
from pathlib import Path

from fastapi import FastAPI

from app.core.config import load_environment

# Legacy CLI integrations read environment variables at module initialization.
load_environment()

from app.api import internal, websocket  # noqa: E402
from app.api.exception_handlers import register_exception_handlers  # noqa: E402
from app.api.middleware import guard  # noqa: E402
from app.api.router.v1.router import router  # noqa: E402
from app.bootstrap import lifespan  # noqa: E402
from app.container import Container  # noqa: E402

log = logging.getLogger(__name__)


def create_app(container: Container | None = None) -> FastAPI:
    app = FastAPI(title="Claude Web", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    if container is not None:
        app.state.container = container
    app.middleware("http")(guard)
    register_exception_handlers(app)
    app.include_router(internal.router)
    app.include_router(websocket.router)
    app.include_router(router, prefix="/api")
    app.include_router(router, prefix="/api/v1", include_in_schema=False)
    mount_frontend(app)
    return app


def mount_frontend(app: FastAPI) -> None:
    """Собранный фронт (frontend/dist) с того же адреса — удобно для туннеля одним портом."""
    from fastapi.staticfiles import StaticFiles

    dist = Path(os.getenv("FRONTEND_DIST", str(Path(__file__).resolve().parents[2] / "frontend" / "dist")))
    if (dist / "index.html").exists():
        app.mount("/", StaticFiles(directory=dist, html=True), name="frontend")
        log.info("Фронт раздаётся из %s", dist)


app = create_app()
