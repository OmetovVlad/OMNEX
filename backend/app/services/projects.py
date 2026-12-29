"""Project operations shared by HTTP, migration and the session runtime."""

import logging
import os
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from app import orchestrator
from app.core.config import Config, norm_path
from app.core.exceptions import InvalidInput
from app.entities.project import MAX_FOLDERS, MAX_PATH, Project, ProjectFolder, clean_name
from app.repositories.projects import ProjectRepository

log = logging.getLogger(__name__)
INTERNAL_DIRS = ("workspaces", "chats", "imported-workspaces", "uploads", "delegation-worktrees")


def suggest_name(path: str) -> str:
    return Path(path).name or path


def _now() -> int:
    return int(time.time() * 1000)


def _index(items: list[Project], project_id: str) -> int:
    for i, project in enumerate(items):
        if project.id == project_id:
            return i
    raise InvalidInput("Проект не найден")


def _unique(items: list[Project], path: str) -> None:
    key = norm_path(path)
    for project in items:
        if any(norm_path(f.path) == key for f in project.folders):
            raise InvalidInput(f"Папка уже в проекте «{project.name}»")


def _folder(project: Project, path: str) -> ProjectFolder:
    key = norm_path(path)
    for folder in project.folders:
        if norm_path(folder.path) == key:
            return folder
    raise InvalidInput("Папки нет в проекте")


class ProjectService:
    def __init__(
        self,
        cfg: Config,
        repository: ProjectRepository,
        on_change: Callable[[list[dict]], None] | None = None,
    ):
        self.cfg = cfg
        self.repository = repository
        self.on_change = on_change

    def list_projects(self) -> tuple[Project, ...]:
        return self.repository.list_projects()

    def get(self, project_id: str) -> Project | None:
        return next((p for p in self.list_projects() if p.id == project_id), None)

    def find_by_folder(self, path: str) -> Project | None:
        key = norm_path(path)
        return next(
            (p for p in self.list_projects() if any(norm_path(f.path) == key for f in p.folders)), None
        )

    def known_folders(self) -> list[dict]:
        out = []
        for root in self.cfg.project_roots:
            r = Path(root)
            if not r.is_dir():
                continue
            out.append({"path": str(r), "name": r.name or str(r), "root": True})
            for d in sorted(r.iterdir(), key=lambda p: p.name.lower()):
                if d.is_dir() and not d.name.startswith("."):
                    out.append({"path": str(d), "name": d.name, "root": False})
        return out

    def check_folder(self, path: str) -> str:
        if not isinstance(path, str) or not path.strip():
            raise InvalidInput("Нужен путь к папке")
        path = path.strip()
        if len(path) > MAX_PATH:
            raise InvalidInput("Слишком длинный путь")
        expanded = Path(os.path.expandvars(path)).expanduser()
        if not expanded.is_absolute():
            raise InvalidInput("Нужен абсолютный путь")
        resolved = Path(os.path.realpath(expanded))
        if not self.cfg.path_allowed(str(resolved)):
            raise InvalidInput("Папка не разрешена")
        data_dir = Path(norm_path(str(self.cfg.data_dir)))
        normalized = Path(norm_path(str(resolved)))
        if normalized == data_dir or any(normalized.is_relative_to(data_dir / d) for d in INTERNAL_DIRS):
            raise InvalidInput("Это служебная папка OMNEX, её нельзя сделать папкой проекта")
        if not resolved.exists():
            raise InvalidInput("Папка не найдена")
        if not resolved.is_dir():
            raise InvalidInput("Это не папка")
        return str(resolved)

    @contextmanager
    def _edit(self) -> Iterator[list[Project]]:
        with self.repository.edit() as items:
            yield items
        if self.on_change:
            try:
                self.on_change([p.public() for p in self.list_projects()])
            except Exception:
                log.exception("Не удалось уведомить подписчиков об изменении проектов")

    def create(
        self,
        name: str | None,
        folders: list[str],
        *,
        hidden: bool = False,
        hidden_at: int | None = None,
        project_id: str | None = None,
    ) -> Project:
        if not isinstance(folders, (list, tuple)) or not folders:
            raise InvalidInput("В проекте должна быть хотя бы одна папка")
        if len(folders) > MAX_FOLDERS:
            raise InvalidInput("Слишком много папок в проекте")
        paths: dict[str, str] = {}
        for folder in folders:
            path = self.check_folder(folder)
            paths.setdefault(norm_path(path), path)
        with self._edit() as items:
            for path in paths.values():
                _unique(items, path)
            now = _now()
            project = Project(
                id=project_id or str(uuid.uuid4()),
                name=clean_name(name if name and name.strip() else suggest_name(next(iter(paths.values())))),
                folders=tuple(ProjectFolder(path=p, primary=i == 0) for i, p in enumerate(paths.values())),
                hidden=hidden,
                hiddenAt=(hidden_at or now) if hidden else None,
                createdAt=now,
                updatedAt=now,
            )
            items.append(project)
        return project

    def _update(self, project_id: str, changes: Callable[[Project, list[Project]], dict]) -> Project:
        with self._edit() as items:
            i = _index(items, project_id)
            project = items[i]
            values = changes(project, items)
            updated = Project.model_validate({**project.model_dump(), **values, "updated_at": _now()})
            items[i] = updated
        return updated

    def rename(self, project_id: str, name: str) -> Project:
        return self._update(project_id, lambda *_: {"name": clean_name(name)})

    def delete(self, project_id: str) -> None:
        with self._edit() as items:
            items.pop(_index(items, project_id))

    def add_folder(self, project_id: str, path: str) -> Project:
        checked = self.check_folder(path)

        def add(project: Project, items: list[Project]) -> dict:
            if any(norm_path(f.path) == norm_path(checked) for f in project.folders):
                raise InvalidInput("Папка уже добавлена в проект")
            if len(project.folders) >= MAX_FOLDERS:
                raise InvalidInput("Слишком много папок в проекте")
            _unique(items, checked)
            return {"folders": (*project.folders, ProjectFolder(path=checked))}

        return self._update(project_id, add)

    def remove_folder(self, project_id: str, path: str) -> Project:
        def remove(project: Project, _: list[Project]) -> dict:
            target = _folder(project, path)
            if len(project.folders) == 1:
                raise InvalidInput("В проекте должна быть хотя бы одна папка")
            if target.primary:
                raise InvalidInput("Нельзя убрать основную папку — сначала назначьте основную другую")
            return {"folders": tuple(f for f in project.folders if f != target)}

        return self._update(project_id, remove)

    def set_primary(self, project_id: str, path: str) -> Project:
        def select(project: Project, _: list[Project]) -> dict:
            target = _folder(project, path)
            return {
                "folders": tuple(ProjectFolder(path=f.path, primary=f == target) for f in project.folders)
            }

        return self._update(project_id, select)

    def set_orchestrator(self, project_id: str, settings: dict | None) -> Project:
        return self._update(project_id, lambda *_: {"orchestrator": orchestrator.active(settings)})

    def set_hidden(self, project_id: str, hidden: bool, at: int | None = None) -> Project:
        def hide(*_) -> dict:
            now = _now()
            if at is not None and not 0 < at <= now:
                raise InvalidInput("Неверное время удаления проекта")
            return {"hidden": hidden, "hidden_at": (at or now) if hidden else None}

        return self._update(project_id, hide)
