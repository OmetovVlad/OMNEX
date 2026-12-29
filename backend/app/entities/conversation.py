from pydantic import BaseModel, ConfigDict, Field


class AgentReference(BaseModel):
    model_config = ConfigDict(extra="allow")
    sid: str


class ConversationRecord(BaseModel):
    """Validate the history envelope without filtering engine-specific fields."""

    model_config = ConfigDict(extra="allow", hide_input_in_errors=True)
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,128}$")
    items: list[dict]
    agents: dict[str, AgentReference]


class SessionFolder(BaseModel):
    cwd: str | None = None
    projectId: str | None = None
