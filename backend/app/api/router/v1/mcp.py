from fastapi import APIRouter, Query

from app.api.dependencies import McpDep
from app.entities.mcp import ServerIn
from app.integrations.mcp_registry import catalog

router = APIRouter(prefix="/codex/mcp")


@router.get("/catalog")
def search_catalog(
    q: str = Query(default="", max_length=200), cursor: str = Query(default="", max_length=2000)
):
    return catalog(q, cursor)


@router.get("")
def installed(service: McpDep):
    return service.installed()


@router.post("")
def install(service: McpDep, body: ServerIn):
    service.install(body)
    return {"ok": True}


@router.delete("/{name}")
def remove(service: McpDep, name: str):
    service.remove(name)
    return {"ok": True}
