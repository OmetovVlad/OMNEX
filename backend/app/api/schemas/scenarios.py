from pydantic import BaseModel, Field


class CreateIn(BaseModel):
    template: str | None = Field(default=None, max_length=60)
    scenario: dict | None = None


class StartIn(BaseModel):
    issue: str | None = Field(default=None, max_length=100)
    text: str | None = Field(default=None, max_length=20000)


class ActionIn(BaseModel):
    action: str = Field(max_length=30)
    text: str | None = Field(default=None, max_length=40000)


class EnabledIn(BaseModel):
    enabled: bool
