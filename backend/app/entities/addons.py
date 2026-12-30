from pydantic import BaseModel, Field

from app.entities.marketplace import SHA

REQUEST_SIZE = 1024 * 1024


class InstallIn(BaseModel):
    repo: str = Field(max_length=140)
    commit: str = Field(pattern=SHA.pattern)


class SettingsIn(BaseModel):
    values: dict[str, str | None] = Field(default_factory=dict)
    mcp: bool | None = None


class FetchIn(BaseModel):
    url: str = Field(max_length=8192)
    method: str = Field(default="GET", pattern=r"^(?:GET|POST|PUT|PATCH|DELETE|HEAD)$")
    headers: dict[str, str] = Field(default_factory=dict, max_length=32)
    body: str | None = Field(default=None, max_length=REQUEST_SIZE)
    as_: str = Field(default="text", alias="as", pattern=r"^(?:text|base64)$")


class StorageIn(BaseModel):
    data: dict
