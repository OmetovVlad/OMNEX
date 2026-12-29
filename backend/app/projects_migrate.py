"""Однократный переход данных к проектам с папками и простым чатам.

Запускается при старте, пока нет `data/projects.json`. Ничего не удаляет: папки, история и
нативные сессии остаются на диске; файлы чатов получают `projectId`, простые чаты переезжают
из `data/workspaces/<sid>` в `data/chats/<sid>` вместе с транскриптами Claude.

Пока переход не закончен, рядом лежит `projects-migration.json`: если процесс прервали или файл
чата не удалось записать, следующий старт повторит переход с того же места.
"""
from __future__ import annotations

import logging
import os
import shutil
from pathlib import Path

from .accounts import SYSTEM_DIR
from .infrastructure.json_storage import read_json, save_json
from .config import norm_path
from .projects import Projects, suggest_name

log = logging.getLogger(__name__)

MANAGED_DIRS = ("workspaces", "chats", "imported-workspaces")


def projects_file(cfg) -> Path:
    return Path(cfg.data_dir) / "projects.json"


def marker_file(cfg) -> Path:
    """Отметка незаконченного перехода."""
    return Path(cfg.data_dir) / "projects-migration.json"


def needs_migration(cfg) -> bool:
    return not projects_file(cfg).exists() or marker_file(cfg).exists()


def _is_managed(cfg, path: str) -> bool:
    """Служебный каталог OMNEX: workspace простого чата, сценарий, импорт."""
    data_dir = Path(norm_path(str(cfg.data_dir)))
    target = Path(norm_path(path))
    return target == data_dir or any(target.is_relative_to(data_dir / name) for name in MANAGED_DIRS)


def _folder_of(cfg, kind: str, data: dict) -> str | None:
    """Папка проекта чата; None для простых чатов и служебных каталогов."""
    folder = data.get("folder", data.get("cwd")) if kind == "conversations" else data.get("cwd")
    if not folder or _is_managed(cfg, folder):
        return None
    return folder


def _read_chats(cfg) -> list[tuple[str, Path, dict]]:
    out = []
    for kind in ("conversations", "codex", "api_sessions"):
        folder = Path(cfg.data_dir) / kind
        if not folder.is_dir():
            continue
        for file in sorted(folder.glob("*.json")):
            data = read_json(file, None)
            if isinstance(data, dict):
                out.append((kind, file, data))
    return out


def _hidden_map(cfg) -> dict[str, int]:
    raw = read_json(Path(cfg.data_dir) / "hidden-projects.json", [])
    out = {}
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, dict) and isinstance(item.get("path"), str) and item["path"] \
                and isinstance(item.get("at"), int):
            out[norm_path(item["path"])] = item["at"]
    return out


def _unique_name(projects: Projects, path: str, taken: set[str]) -> str:
    base = suggest_name(path)
    name = base
    if name in taken:
        parent = Path(path).parent.name
        name = f"{base} ({parent})" if parent else base
    index = 2
    while name in taken:
        name = f"{base} {index}"
        index += 1
    taken.add(name)
    return name


def _sanitize(path: str) -> str:
    from claude_agent_sdk._internal.sessions import _sanitize_path
    return _sanitize_path(path)


def _claude_dirs(cfg) -> list[Path]:
    dirs = []
    shared = SYSTEM_DIR.get("claude", Path.home() / ".claude") / "projects"
    dirs.append(shared)
    accounts = Path(cfg.data_dir) / "accounts"
    if accounts.is_dir():
        for child in accounts.iterdir():
            path = child / "projects"
            if path.is_dir() and not _is_link(path) and path not in dirs:
                dirs.append(path)
    return dirs


def _is_link(path: Path) -> bool:
    return path.is_symlink() or bool(getattr(path, "is_junction", lambda: False)())


def _claude_sids(name: str, data: dict) -> list[str]:
    """Нативные сессии Claude этого чата: у общего чата id сессии свой, не равный id чата."""
    agent = (data.get("agents") or {}).get("claude") if isinstance(data.get("agents"), dict) else None
    sids = [agent.get("sid") if isinstance(agent, dict) else None, data.get("id") or name]
    return list(dict.fromkeys(str(sid) for sid in sids if sid))


def _move_claude_transcript(sid: str, old_cwd: str, new_cwd: str, dirs: list[Path]) -> bool:
    moved = False
    for projects_dir in dirs:
        for old_path, new_path in ((old_cwd, new_cwd), (os.path.realpath(old_cwd), os.path.realpath(new_cwd))):
            old_dir, new_dir = projects_dir / _sanitize(old_path), projects_dir / _sanitize(new_path)
            if old_dir == new_dir or not old_dir.is_dir():
                continue
            try:
                new_dir.mkdir(parents=True, exist_ok=True)
                for source in (old_dir / f"{sid}.jsonl", old_dir / sid):
                    if not source.exists():
                        continue
                    target = new_dir / source.name
                    if target.exists():
                        log.warning("Транскрипт %s уже есть в %s — оставляю старый файл", target.name, new_dir)
                        continue
                    shutil.move(str(source), str(target))
                    moved = True
                try:
                    old_dir.rmdir()  # только если папка опустела
                except OSError:
                    pass
            except OSError:
                log.warning("Не удалось перенести транскрипт Claude %s", sid, exc_info=True)
    return moved


def _move_workspace(cfg, refs: dict[str, list[tuple[str, Path, dict]]], claude_dirs: list[Path]) -> dict[str, str]:
    """Переносит data/workspaces/<name> в data/chats/<name>. Возвращает old norm → new."""
    data_dir = Path(cfg.data_dir)
    workspaces, chats = data_dir / "workspaces", data_dir / "chats"
    moves: dict[str, str] = {}
    for name, records in refs.items():
        old, new = workspaces / name, chats / name
        if old.is_dir():
            if _is_link(old):
                continue
            if new.exists():
                log.warning("Папка %s уже существует — оставляю рабочую папку на месте", new)
                continue
            try:
                new.parent.mkdir(parents=True, exist_ok=True)
                old.rename(new)  # не shutil.move: занятую папку он скопировал бы и наполовину удалил
            except OSError:
                log.warning("Рабочая папка %s занята — чат продолжит работать в ней", old, exc_info=True)
                continue
        elif not new.is_dir():
            continue  # ни старой, ни новой папки; если новая есть — её перенёс прерванный прошлый запуск
        moves[norm_path(str(old))] = str(new)
        for _, _, data in records:
            for sid in _claude_sids(name, data):
                _move_claude_transcript(sid, str(old), str(new), claude_dirs)
    return moves


def _without_containers(candidates: dict[str, str]) -> dict[str, str]:
    """Убирает папки-контейнеры: в них лежат другие папки-кандидаты, это каталог проектов, а не проект.

    Папка со своим git-репозиторием — проект, даже если чаты открывали и в её подпапках (например, в docs).
    Чаты в папке-контейнере остаются чатами с папкой без проекта.
    """
    paths = {key: Path(key) for key in candidates}
    containers = {key for key, path in paths.items()
                  if any(other != key and other_path.is_relative_to(path) for other, other_path in paths.items())
                  and not (Path(candidates[key]) / ".git").exists()}  # у worktree и submodule .git — файл
    if containers:
        log.info("Папки-контейнеры остаются без проекта: %s",
                 ", ".join(sorted(candidates[key] for key in containers)))
    return {key: path for key, path in candidates.items() if key not in containers}


def _apply_chat(cfg, kind: str, file: Path, data: dict, project_ids: dict[str, str], moves: dict[str, str]) -> bool:
    changed = False
    folder = _folder_of(cfg, kind, data)
    if kind == "conversations" and "folder" not in data:
        data["folder"] = folder  # у старых чатов поле отсутствовало
        changed = True
    project_id = project_ids.get(norm_path(folder)) if folder else None
    if project_id:
        if data.get("projectId") != project_id:
            data["projectId"] = project_id
            changed = True
    elif "projectId" in data and data["projectId"] is not None:
        data["projectId"] = None
        changed = True
    cwd = data.get("cwd")
    if cwd and norm_path(cwd) in moves:
        data["cwd"] = moves[norm_path(cwd)]
        changed = True
    if changed:
        save_json(file, data)
    return changed


def migrate(cfg, *, claude_projects_dirs: list[Path] | None = None) -> dict:
    """Создаёт projects.json по чатам и переносит простые чаты в data/chats.

    Возвращает сводку: проекты, чаты с projectId, перенесённые рабочие папки.
    """
    if not needs_migration(cfg):
        return {"migrated": False}
    save_json(marker_file(cfg), {"version": 1})
    chats = _read_chats(cfg)
    # 1. Папки-кандидаты: существуют, разрешены и не служебные.
    candidates: dict[str, str] = {}
    for kind, _, data in chats:
        folder = _folder_of(cfg, kind, data)
        if not folder or data.get("items") == []:  # пустой чат, открытый без единого сообщения, — не повод для проекта
            continue
        key = norm_path(folder)
        if key in candidates:
            continue
        if Path(folder).is_dir() and cfg.path_allowed(folder):
            candidates[key] = folder
    candidates = _without_containers(candidates)
    # 2. Проект на каждую папку; имя — по папке, при совпадении с родителем.
    projects = Projects(cfg)
    taken = {item["name"] for item in projects.public()}
    hidden = _hidden_map(cfg)
    project_ids: dict[str, str] = {}
    for key, path in candidates.items():
        existing = projects.find_by_folder(path)
        if existing:  # создан прерванным прошлым запуском
            project_ids[key] = existing["id"]
            continue
        try:
            project = projects.create(_unique_name(projects, path, taken), [path])
        except ValueError as exc:
            log.warning("Папка %s пропущена при миграции: %s", path, exc)
            continue
        project_ids[key] = project["id"]
        if key in hidden:
            try:
                projects.set_hidden(project["id"], True, at=hidden[key])
            except ValueError:
                log.warning("Неверное время скрытия проекта %s", path)
    # 3. Простые чаты в data/workspaces: какие каталоги переносить.
    workspaces = Path(cfg.data_dir) / "workspaces"
    refs: dict[str, list[tuple[str, Path, dict]]] = {}
    for kind, file, data in chats:
        folder = _folder_of(cfg, kind, data)
        cwd = data.get("cwd")
        if folder is not None or not cwd:
            continue
        path = Path(norm_path(cwd))
        if path.parent == Path(norm_path(str(workspaces))) and path.name != "scenarios":
            refs.setdefault(path.name, []).append((kind, file, data))
    moves = _move_workspace(cfg, refs, claude_projects_dirs if claude_projects_dirs is not None else _claude_dirs(cfg))
    # 4. projectId и новые cwd в файлах чатов.
    updated = failed = 0
    for kind, file, data in chats:
        try:
            if _apply_chat(cfg, kind, file, data, project_ids, moves):
                updated += 1
        except OSError:
            failed += 1
            log.warning("Не удалось обновить чат %s — повторю при следующем старте", file, exc_info=True)
    if not failed:
        if not projects_file(cfg).exists():
            projects.save()  # переносить было нечего: отмечаем, что переход выполнен
        marker_file(cfg).unlink(missing_ok=True)
    return {"migrated": True, "projects": len(project_ids), "chats": updated, "moved": len(moves), "failed": failed}


def log_summary(result: dict) -> None:
    if result.get("migrated"):
        log.info("Миграция проектов: создано проектов %s, обновлено чатов %s, перенесено папок %s, ошибок %s",
                 result.get("projects"), result.get("chats"), result.get("moved"), result.get("failed", 0))
