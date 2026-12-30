from typing import Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.exceptions import InvalidInput

MAX_FOLDERS = 32
MAX_PATH = 4096


def clean_name(value: str) -> str:
    if not isinstance(value, str) or not (name := " ".join(value.split())):
        raise InvalidInput("Нужно название проекта")
    if len(name) > 120:
        raise InvalidInput("Слишком длинное название проекта")
    return name


class ProjectFolder(BaseModel, frozen=True):
    path: str = Field(min_length=1, max_length=MAX_PATH)
    primary: bool = False


class ProjectOrchestratorSettings(BaseModel, frozen=True):
    on: bool
    engine: str
    account: str | None
    model: str
    effort: str | None


class Project(BaseModel, frozen=True):
    model_config = ConfigDict(populate_by_name=True)
    id: str
    name: str
    folders: tuple[ProjectFolder, ...] = Field(min_length=1)
    orchestrator: ProjectOrchestratorSettings | None = None
    hidden: bool = False
    hidden_at: int | None = Field(default=None, alias="hiddenAt")
    created_at: int = Field(alias="createdAt")
    updated_at: int = Field(alias="updatedAt")

    _clean_name = field_validator("name")(clean_name)

    @model_validator(mode="after")
    def check_primary(self) -> Self:
        if sum(f.primary for f in self.folders) != 1:
            raise ValueError("У проекта должна быть одна основная папка")
        return self

    @property
    def primary(self) -> str:
        return next(f.path for f in self.folders if f.primary)

    def public(self) -> dict:
        return self.model_dump(mode="json", by_alias=True)
