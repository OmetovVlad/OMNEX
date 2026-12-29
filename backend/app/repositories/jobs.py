import json
from pathlib import Path

from app.infrastructure.json_storage import save_json


class JobRepository:
    def __init__(self, data_dir: Path, engine: str):
        self.path = data_dir / f"{engine}-jobs.json"

    def load(self) -> list[dict]:
        return json.loads(self.path.read_text("utf-8")) if self.path.exists() else []

    def save(self, jobs: list[dict]) -> None:
        save_json(self.path, jobs)
