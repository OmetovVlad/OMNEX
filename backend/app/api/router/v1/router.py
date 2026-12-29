from fastapi import APIRouter, Depends

from app import mcp
from app.api.dependencies import require_auth
from app.scenarios import api as scenarios_api

from . import (
    accounts,
    addons,
    agents,
    argus,
    auth,
    browser,
    files,
    filesystem,
    git,
    jobs,
    limits,
    local_services,
    marketplace,
    preferences,
    projects,
    sessions,
    skills,
    system,
    theme_assets,
)

router = APIRouter()
router.include_router(auth.router)
router.include_router(files.public_router)
router.include_router(theme_assets.router)

private = APIRouter(dependencies=[Depends(require_auth)])
for module in (
    mcp,
    marketplace,
    addons,
    argus,
    preferences,
    scenarios_api,
    system,
    sessions,
    limits,
    accounts,
    agents,
    skills,
    files,
    jobs,
    filesystem,
    git,
    local_services,
    browser,
    projects,
):
    private.include_router(module.router)
router.include_router(private)
