from pathlib import Path

from app.infrastructure.json_storage import read_json, save_json


class LimitRepository:
    def __init__(self, data_dir: Path):
        self.path = data_dir / "limits.json"
        self.data: dict[str, dict] = read_json(self.path, {})

    def store(self, account: str, limits: dict) -> None:
        # Keep live usage current even when persisting this cache fails.
        self.data[account] = limits
        save_json(self.path, self.data)

    def remove(self, account: str) -> None:
        self.data.pop(account, None)
        save_json(self.path, self.data)
