from pydantic import BaseModel, Field


class ProjectCreateRequest(BaseModel):
    name: str | None = None
    folders: list[str] = Field(default_factory=list, json_schema_extra={"default": []})


class ProjectRenameRequest(BaseModel):
    name: str


class ProjectFolderRequest(BaseModel):
    path: str


class ProjectOrchestrator(BaseModel):
    orchestrator: dict | None


class ProjectHiddenRequest(BaseModel):
    hidden: bool
    at: int | None = None


class KnownFolder(BaseModel):
    name: str
    path: str
    root: bool
