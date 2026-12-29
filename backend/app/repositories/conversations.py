import logging
from collections.abc import Iterator
from pathlib import Path

from app.entities.conversation import ConversationRecord
from app.infrastructure.json_storage import save_json

log = logging.getLogger(__name__)


class ConversationRepository:
    """The event loop owns live records. Each save replaces a single snapshot."""

    def __init__(self, data_dir: Path):
        self.root = data_dir / "conversations"
        self.root.mkdir(parents=True, exist_ok=True)

    def load(self) -> Iterator[dict]:
        for path in self.root.glob("*.json"):
            try:
                record = ConversationRecord.model_validate_json(path.read_bytes())
                if path.stem != record.id:
                    raise ValueError("Conversation id does not match the filename")
            except (OSError, ValueError):
                log.exception("Cannot read conversation %s", path)
                continue
            yield record.model_dump()

    def save(self, data: dict) -> None:
        save_json(self.root / f"{data['id']}.json", data, indent=None)
