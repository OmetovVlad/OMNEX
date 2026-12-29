from fastapi import APIRouter

from app.api.dependencies import ManagerDep, ProjectsDep, ProjectSessionsDep
from app.api.schemas.projects import (
    KnownFolder,
    ProjectCreateRequest,
    ProjectFolderRequest,
    ProjectHiddenRequest,
    ProjectOrchestrator,
    ProjectRenameRequest,
)
from app.core.exceptions import InvalidInput
from app.entities.project import Project

router = APIRouter(prefix="/projects", tags=["Projects"])


@router.get("/known-folders")
def projects_known_folders(service: ProjectsDep) -> list[KnownFolder]:
    return [KnownFolder.model_validate(f) for f in service.known_folders()]


@router.get("")
async def projects_list(service: ProjectsDep) -> list[Project]:
    return list(service.list_projects())


@router.post("")
async def project_create(body: ProjectCreateRequest, service: ProjectsDep) -> Project:
    return service.create(body.name, body.folders)


@router.patch("/{project_id}")
async def project_rename(project_id: str, body: ProjectRenameRequest, service: ProjectsDep) -> Project:
    return service.rename(project_id, body.name)


@router.delete("/{project_id}")
async def project_delete(project_id: str, service: ProjectSessionsDep) -> dict[str, bool]:
    service.delete(project_id)
    return {"ok": True}


@router.post("/{project_id}/folders")
async def project_add_folder(project_id: str, body: ProjectFolderRequest, service: ProjectsDep) -> Project:
    return service.add_folder(project_id, body.path)


@router.delete("/{project_id}/folders")
async def project_remove_folder(project_id: str, path: str, service: ProjectSessionsDep) -> Project:
    return service.remove_folder(project_id, path)


@router.post("/{project_id}/primary")
async def project_set_primary(project_id: str, body: ProjectFolderRequest, service: ProjectsDep) -> Project:
    return service.set_primary(project_id, body.path)


@router.post("/{project_id}/hidden")
async def project_hide(project_id: str, body: ProjectHiddenRequest, service: ProjectsDep) -> Project:
    return service.set_hidden(project_id, body.hidden, body.at)


@router.put("/{project_id}/orchestrator")
async def project_orchestrator(
    project_id: str, body: ProjectOrchestrator, service: ProjectsDep, mgr: ManagerDep
) -> Project:
    try:
        settings = mgr.check_lead(body.orchestrator) if body.orchestrator else None
    except ValueError as exc:
        raise InvalidInput(str(exc)) from None
    return service.set_orchestrator(project_id, settings)
