"""Existing links on disk. A native CLI session may protect a folder but is never rewritten."""

from collections.abc import Callable
from pathlib import Path

from app.core.config import norm_path
from app.infrastructure.json_storage import read_json, save_json


class ProjectLinks:
    def __init__(
        self, data_dir: Path, list_codex: Callable[[], list[dict]], is_worker: Callable[[str], bool]
    ):
        self.codex = data_dir / "codex"
        self.api = data_dir / "api_sessions"
        self.list_codex = list_codex
        self.is_worker = is_worker

    def folder_in_use(self, path: str) -> bool:
        key = norm_path(path)
        if any(
            row.get("cwd") and norm_path(row["cwd"]) == key and not self.is_worker(row["id"])
            for row in self.list_codex()
        ):
            return True
        for file in self.api.glob("*.json"):
            data = read_json(file)
            if (
                isinstance(data, dict)
                and data.get("cwd")
                and norm_path(data["cwd"]) == key
                and not self.is_worker(file.stem)
            ):
                return True
        return False

    def detach(self, project_id: str) -> None:
        for folder in (self.codex, self.api):
            for file in folder.glob("*.json"):
                data = read_json(file)
                if isinstance(data, dict) and data.get("projectId") == project_id:
                    save_json(file, {**data, "projectId": None})
