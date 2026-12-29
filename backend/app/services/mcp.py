from dataclasses import dataclass

from app.core.exceptions import Conflict, NotFound, StorageFailure
from app.entities.mcp import RESERVED, ServerIn, server_config, validate_name
from app.repositories.mcp import McpRepository


@dataclass(frozen=True)
class McpService:
    repository: McpRepository

    def installed(self) -> list[dict]:
        try:
            return [
                {
                    "name": name,
                    "transport": "http" if "url" in conf else "stdio",
                    "enabled": conf.get("enabled", True),
                }
                for name, conf in self.repository.servers().items()
                if name not in RESERVED
            ]
        except (AttributeError, TypeError):
            raise StorageFailure("Не удалось прочитать конфигурацию Codex") from None

    def install(self, body: ServerIn) -> None:
        config = server_config(body)
        with self.repository.edit() as servers:
            if body.name in servers:
                raise Conflict("Сервер с таким именем уже настроен. Выберите другое имя.")
            servers[body.name] = config

    def remove(self, name: str) -> None:
        validate_name(name)
        with self.repository.edit() as servers:
            if name not in servers:
                raise NotFound("Сервер не найден в личной конфигурации Codex")
            del servers[name]
