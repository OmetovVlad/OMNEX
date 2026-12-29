"""Version 1 project file. Repair legacy folder records before model validation."""

import json
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from pydantic import ValidationError

from app import orchestrator
from app.core.config import norm_path
from app.core.exceptions import StorageFailure
from app.entities.project import MAX_PATH, Project
from app.infrastructure.json_storage import save_json


def _restore(record: object) -> Project | None:
    if not isinstance(record, dict) or not isinstance(record.get("folders"), list):
        return None
    paths: dict[str, str] = {}
    primary = None
    for folder in record["folders"]:
        path = folder.get("path") if isinstance(folder, dict) else folder
        if not isinstance(path, str) or not path or len(path) > MAX_PATH:
            continue
        key = norm_path(path)
        if key in paths:
            continue
        paths[key] = path
        if not primary and isinstance(folder, dict) and folder.get("primary"):
            primary = path
    if not paths:
        return None
    primary = primary or next(iter(paths.values()))
    now = int(time.time() * 1000)
    hidden = bool(record.get("hidden"))
    at = record.get("hiddenAt")
    try:
        return Project.model_validate(
            {
                "id": record.get("id"),
                "name": record.get("name"),
                "folders": [{"path": p, "primary": p == primary} for p in paths.values()],
                "hidden": hidden,
                "orchestrator": orchestrator.active(orchestrator.clean(record.get("orchestrator"))),
                "hiddenAt": at if hidden and isinstance(at, int) else None,
                **{
                    k: record[k] if isinstance(record.get(k), int) else now
                    for k in ("createdAt", "updatedAt")
                },
            }
        )
    except ValidationError:
        return None


class ProjectRepository:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        self._read_error = False
        self._items = self._load()

    def _load(self) -> tuple[Project, ...]:
        try:
            data = json.loads(self.path.read_text("utf-8"))
        except FileNotFoundError:
            return ()
        except (OSError, ValueError):
            self._read_error = True
            return ()
        records = data.get("projects") if isinstance(data, dict) else data
        if not isinstance(records, list):
            self._read_error = True
            return ()
        return tuple(project for row in records if (project := _restore(row)) is not None)

    def list_projects(self) -> tuple[Project, ...]:
        with self._lock:
            return self._items

    @contextmanager
    def edit(self) -> Iterator[list[Project]]:
        """Commit a new snapshot only after the atomic write succeeds."""
        with self._lock:
            if self._read_error:
                raise StorageFailure("Не удалось прочитать projects.json, запись отменена")
            draft = list(self._items)
            yield draft
            try:
                save_json(self.path, {"version": 1, "projects": [p.public() for p in draft]})
            except OSError as exc:
                raise StorageFailure("Не удалось сохранить проекты") from exc
            self._items = tuple(draft)
