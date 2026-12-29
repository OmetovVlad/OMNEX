"""Compatibility API for dict-based session consumers and the startup migration."""

from pathlib import Path

from .config import norm_path
from .repositories.projects import ProjectRepository
from .services.projects import ProjectService
from .services.projects import suggest_name as suggest_name


def extra_folders(folders, cwd: str | None, *extra: str) -> list[str]:
    """Папки, которые движку надо добавить помимо основной cwd: остальные папки проекта и extra.

    Порядок сохраняется, дубликаты (включая саму cwd) убираются.
    """
    seen = {norm_path(cwd)} if cwd else set()
    out = []
    for path in (*(folders or ()), *extra):
        if not path:
            continue
        key = norm_path(path)
        if key in seen:
            continue
        seen.add(key)
        out.append(path)
    return out


class Projects:
    def __init__(self, cfg, on_change=None):
        self.service = ProjectService(cfg, ProjectRepository(Path(cfg.data_dir) / "projects.json"), on_change)

    @property
    def on_change(self):
        return self.service.on_change

    @on_change.setter
    def on_change(self, callback):
        self.service.on_change = callback

    def save(self) -> None:
        with self.service.repository.edit():
            pass

    def public(self) -> list[dict]:
        return [project.public() for project in self.service.list_projects()]

    def get(self, project_id: str) -> dict | None:
        project = self.service.get(project_id)
        return project.public() if project else None

    def exists(self, project_id: str) -> bool:
        return self.service.get(project_id) is not None

    def folders_of(self, project_id: str) -> list[str]:
        """Папки проекта, основная первой; пустой список, если проекта нет."""
        item = self.get(project_id)
        if not item:
            return []
        folders = [f["path"] for f in item["folders"] if f["primary"]]
        return folders + [f["path"] for f in item["folders"] if not f["primary"]]

    def primary_of(self, project_id: str | None) -> str | None:
        if not project_id:
            return None
        item = self.get(project_id)
        return next((f["path"] for f in item["folders"] if f["primary"]), None) if item else None

    def allowed_roots(self, project_id: str | None) -> tuple[str, ...]:
        return tuple(self.folders_of(project_id)) if project_id else ()

    def contains(self, project_id: str, folder: str) -> bool:
        key = norm_path(folder)
        return any(norm_path(path) == key for path in self.folders_of(project_id))

    def find_by_folder(self, folder: str | None) -> dict | None:
        """Проект, которому принадлежит папка (для миграции и группировки)."""
        if not folder:
            return None
        project = self.service.find_by_folder(folder)
        return project.public() if project else None

    def create(self, name, folders, **options) -> dict:
        return self.service.create(name, folders, **options).public()

    def update(self, project_id: str, name: str) -> dict:
        return self.service.rename(project_id, name).public()

    def delete(self, project_id: str) -> bool:
        if not self.exists(project_id):
            return False
        self.service.delete(project_id)
        return True

    def add_folder(self, project_id: str, path: str) -> dict:
        return self.service.add_folder(project_id, path).public()

    def remove_folder(self, project_id: str, path: str) -> dict:
        return self.service.remove_folder(project_id, path).public()

    def set_primary(self, project_id: str, path: str) -> dict:
        return self.service.set_primary(project_id, path).public()

    def set_orchestrator(self, project_id: str, settings: dict | None) -> dict:
        return self.service.set_orchestrator(project_id, settings).public()

    def set_hidden(self, project_id: str, hidden: bool, at: int | None = None) -> dict:
        return self.service.set_hidden(project_id, hidden, at).public()
