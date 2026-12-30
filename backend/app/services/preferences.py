import asyncio
from collections.abc import Callable

from app.core.exceptions import StorageFailure
from app.repositories.preferences import PreferenceRepository


class PreferenceService:
    def __init__(self, repository: PreferenceRepository, publish: Callable[[dict], None]):
        self.repository = repository
        self.publish = publish

    def public(self) -> dict[str, str | None]:
        return self.repository.public()

    async def update(self, values: dict[str, str | None], origin: str) -> list[str]:
        try:
            changed = await asyncio.to_thread(self.repository.update, values)
        except OSError as exc:
            raise StorageFailure("Не удалось сохранить настройки") from exc
        if changed:
            self.publish({"type": "ui_prefs", "values": changed, "origin": origin})
        return sorted(changed)
