"""Проекты с одной или несколькими папками.

Проект — это имя и список папок на диске; ровно одна папка основная. Чаты ссылаются на проект
по `projectId` и работают в одной из его папок. Файлы и папки на диске здесь никогда не
удаляются и не изменяются — хранилище только запоминает выбор пользователя.
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Callable

from . import orchestrator
from .accounts import save_json
from .config import norm_path

MAX_NAME = 120
MAX_PATH = 4096
MAX_FOLDERS = 32
# Служебные каталоги OMNEX: их нельзя назначать папками проекта — там история, вложения и
# рабочие каталоги чатов, а не код пользователя.
INTERNAL_DIRS = ("workspaces", "chats", "imported-workspaces", "uploads", "delegation-worktrees")


def _clean_name(name) -> str:
    if not isinstance(name, str):
        raise ValueError("Нужно название проекта")
    name = " ".join(name.split())
    if not name:
        raise ValueError("Нужно название проекта")
    if len(name) > MAX_NAME:
        raise ValueError("Слишком длинное название проекта")
    return name


def suggest_name(path: str) -> str:
    """Название проекта по умолчанию — имя папки."""
    return Path(path).name or str(path)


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
    def __init__(self, cfg, on_change: Callable[[list[dict]], None] | None = None):
        self.cfg = cfg
        self.path = Path(cfg.data_dir) / "projects.json"
        self.lock = threading.Lock()
        self.on_change = on_change
        self.items: list[dict] = self._load()

    # --- хранилище ---
    def _load(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text("utf-8"))
        except (OSError, ValueError):
            return []
        records = data.get("projects") if isinstance(data, dict) else data
        items = []
        for record in records if isinstance(records, list) else []:
            item = self._normalize(record)
            if item is not None:
                items.append(item)
        return items

    def _normalize(self, record) -> dict | None:
        if not isinstance(record, dict) or not isinstance(record.get("id"), str):
            return None
        try:
            name = _clean_name(record.get("name"))
        except ValueError:
            return None
        folders, seen = [], set()
        for folder in record.get("folders") or []:
            path = folder.get("path") if isinstance(folder, dict) else folder
            if not isinstance(path, str) or not path or len(path) > MAX_PATH:
                continue
            key = norm_path(path)
            if key in seen:
                continue
            seen.add(key)
            folders.append({"path": path, "primary": bool(folder.get("primary")) if isinstance(folder, dict) else False})
        if not folders:
            return None
        # Основная папка всегда одна: первая помеченная или, если меток нет, первая в списке.
        primary = next((f for f in folders if f["primary"]), folders[0])
        for folder in folders:
            folder["primary"] = folder is primary
        now = int(time.time() * 1000)
        hidden = bool(record.get("hidden"))
        at = record.get("hiddenAt") if isinstance(record.get("hiddenAt"), int) else None
        return {
            "id": record["id"],
            "name": name,
            "folders": folders,
            "hidden": hidden,
            "hiddenAt": at if hidden else None,
            # режим оркестратора для новых чатов проекта; None — новые чаты начинают без него
            "orchestrator": orchestrator.active(orchestrator.clean(record.get("orchestrator"))),
            "createdAt": record.get("createdAt") if isinstance(record.get("createdAt"), int) else now,
            "updatedAt": record.get("updatedAt") if isinstance(record.get("updatedAt"), int) else now,
        }

    def save(self) -> None:
        with self.lock:
            self._write()

    def _write(self) -> None:
        save_json(self.path, {"version": 1, "projects": self.items})

    def _notify(self) -> None:
        if self.on_change is not None:
            try:
                self.on_change(self.public())
            except Exception:  # noqa: BLE001 — подписчик не должен ломать сохранение
                pass

    @staticmethod
    def _copy(item: dict) -> dict:
        return {**item, "folders": [dict(folder) for folder in item["folders"]]}

    def public(self) -> list[dict]:
        with self.lock:
            return [self._copy(item) for item in self.items]

    # --- чтение ---
    def get(self, project_id: str) -> dict | None:
        with self.lock:
            item = next((p for p in self.items if p["id"] == project_id), None)
            return self._copy(item) if item else None

    def exists(self, project_id: str) -> bool:
        with self.lock:
            return any(p["id"] == project_id for p in self.items)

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
        key = norm_path(folder)
        for item in self.public():
            if any(norm_path(f["path"]) == key for f in item["folders"]):
                return item
        return None

    # --- проверка путей ---
    def check_folder(self, path) -> str:
        """Проверенная и каноническая папка проекта; ValueError с понятной причиной."""
        if not isinstance(path, str) or not path.strip():
            raise ValueError("Нужен путь к папке")
        path = path.strip()
        if len(path) > MAX_PATH:
            raise ValueError("Слишком длинный путь")
        expanded = Path(os.path.expandvars(path)).expanduser()
        if not expanded.is_absolute():
            raise ValueError("Нужен абсолютный путь")
        resolved = Path(os.path.realpath(expanded))
        if not self.cfg.path_allowed(str(resolved)):
            raise ValueError("Папка не разрешена")
        if self._is_internal(resolved):
            raise ValueError("Это служебная папка OMNEX, её нельзя сделать папкой проекта")
        if not resolved.exists():
            raise ValueError("Папка не найдена")
        if not resolved.is_dir():
            raise ValueError("Это не папка")
        return str(resolved)

    def _is_internal(self, resolved: Path) -> bool:
        data_dir = Path(norm_path(str(self.cfg.data_dir)))
        path = Path(norm_path(str(resolved)))
        if path == data_dir:
            return True
        return any(path.is_relative_to(data_dir / name) for name in INTERNAL_DIRS)

    def _folder_in_use(self, path: str, *, exclude: str | None = None) -> dict | None:
        key = norm_path(path)
        for item in self.items:
            if item["id"] == exclude:
                continue
            if any(norm_path(f["path"]) == key for f in item["folders"]):
                return item
        return None

    def _find(self, project_id: str) -> dict:
        item = next((p for p in self.items if p["id"] == project_id), None)
        if item is None:
            raise ValueError("Проект не найден")
        return item

    # --- изменения ---
    def create(self, name: str | None, folders: list[str], *, hidden: bool = False,
               hidden_at: int | None = None, project_id: str | None = None) -> dict:
        """Новый проект. Первая папка становится основной; имя можно не указывать."""
        if not isinstance(folders, (list, tuple)) or not folders:
            raise ValueError("В проекте должна быть хотя бы одна папка")
        if len(folders) > MAX_FOLDERS:
            raise ValueError("Слишком много папок в проекте")
        checked: list[str] = []
        for folder in folders:
            path = self.check_folder(folder)
            if any(norm_path(path) == norm_path(seen) for seen in checked):
                continue
            checked.append(path)
        with self.lock:
            for path in checked:
                other = self._folder_in_use(path)
                if other:
                    raise ValueError(f"Папка уже в проекте «{other['name']}»")
            clean_name = _clean_name(name if name is not None and str(name).strip() else suggest_name(checked[0]))
            now = int(time.time() * 1000)
            item = {
                "id": project_id or str(uuid.uuid4()),
                "name": clean_name,
                "folders": [{"path": path, "primary": index == 0} for index, path in enumerate(checked)],
                "hidden": bool(hidden),
                "hiddenAt": (hidden_at or now) if hidden else None,
                "orchestrator": None,
                "createdAt": now,
                "updatedAt": now,
            }
            self.items.append(item)
            self._write()
            result = self._copy(item)
        self._notify()
        return result

    def update(self, project_id: str, name: str) -> dict:
        clean_name = _clean_name(name)
        with self.lock:
            item = self._find(project_id)
            item["name"] = clean_name
            item["updatedAt"] = int(time.time() * 1000)
            self._write()
            result = self._copy(item)
        self._notify()
        return result

    def delete(self, project_id: str) -> bool:
        with self.lock:
            item = next((p for p in self.items if p["id"] == project_id), None)
            if item is None:
                return False
            self.items = [p for p in self.items if p["id"] != project_id]
            self._write()
        self._notify()
        return True

    def add_folder(self, project_id: str, path: str) -> dict:
        checked = self.check_folder(path)
        with self.lock:
            item = self._find(project_id)
            if any(norm_path(f["path"]) == norm_path(checked) for f in item["folders"]):
                raise ValueError("Папка уже добавлена в проект")
            if len(item["folders"]) >= MAX_FOLDERS:
                raise ValueError("Слишком много папок в проекте")
            other = self._folder_in_use(checked, exclude=project_id)
            if other:
                raise ValueError(f"Папка уже в проекте «{other['name']}»")
            item["folders"].append({"path": checked, "primary": False})
            item["updatedAt"] = int(time.time() * 1000)
            self._write()
            result = self._copy(item)
        self._notify()
        return result

    def remove_folder(self, project_id: str, path: str) -> dict:
        key = norm_path(path)
        with self.lock:
            item = self._find(project_id)
            target = next((f for f in item["folders"] if norm_path(f["path"]) == key), None)
            if target is None:
                raise ValueError("Папки нет в проекте")
            if len(item["folders"]) == 1:
                raise ValueError("В проекте должна быть хотя бы одна папка")
            if target["primary"]:
                raise ValueError("Нельзя убрать основную папку — сначала назначьте основную другую")
            item["folders"] = [f for f in item["folders"] if f is not target]
            item["updatedAt"] = int(time.time() * 1000)
            self._write()
            result = self._copy(item)
        self._notify()
        return result

    def set_primary(self, project_id: str, path: str) -> dict:
        key = norm_path(path)
        with self.lock:
            item = self._find(project_id)
            target = next((f for f in item["folders"] if norm_path(f["path"]) == key), None)
            if target is None:
                raise ValueError("Папки нет в проекте")
            for folder in item["folders"]:
                folder["primary"] = folder is target
            item["updatedAt"] = int(time.time() * 1000)
            self._write()
            result = self._copy(item)
        self._notify()
        return result

    def set_orchestrator(self, project_id: str, settings: dict | None) -> dict:
        """Режим оркестратора для новых чатов проекта; уже созданные чаты не меняются."""
        with self.lock:
            item = self._find(project_id)
            item["orchestrator"] = orchestrator.active(settings)
            item["updatedAt"] = int(time.time() * 1000)
            self._write()
            result = self._copy(item)
        self._notify()
        return result

    def set_hidden(self, project_id: str, hidden: bool, at: int | None = None) -> dict:
        """Скрыть проект из панели. at — прежний момент скрытия: так «Вернуть» откатывает повторное удаление."""
        with self.lock:
            item = self._find(project_id)
            now = int(time.time() * 1000)
            if at is not None and not 0 < at <= now:
                raise ValueError("Неверное время удаления проекта")
            item["hidden"] = bool(hidden)
            item["hiddenAt"] = (at or now) if hidden else None
            item["updatedAt"] = now
            self._write()
            result = self._copy(item)
        self._notify()
        return result
