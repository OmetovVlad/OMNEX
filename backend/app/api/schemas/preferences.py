from pydantic import BaseModel, Field

from app.repositories.preferences import MAX_KEYS


class Changes(BaseModel):
    values: dict[str, str | None] = Field(max_length=MAX_KEYS)
    origin: str = Field(default="", max_length=64)  # вкладка-источник: своё эхо она пропускает
