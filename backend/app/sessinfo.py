"""Сведения о сессиях Claude Code с исправленной папкой (cwd).

SDK ищет поле "cwd" только в первых 64 КБ файла сессии. Если чат начался с картинки
(скриншот в base64 — десятки КБ в первой же строке), поле туда не попадает, и SDK
возвращает cwd=None: чат пропадает из списка проекта, а отправка сообщения падает
с «Папка проекта не разрешена». Здесь недостающий cwd дочитывается из файла.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import re
import tempfile
from pathlib import Path

import claude_agent_sdk as sdk
from claude_agent_sdk._internal.sessions import _get_projects_dir

log = logging.getLogger(__name__)

_cache: dict[str, str | None] = {}  # sid → cwd; папка сессии не меняется


def is_internal_workspace(cwd: str | None, data_dir: Path) -> bool:
    if not cwd:
        return False
    workspace = Path(cwd)
    if workspace.is_relative_to(data_dir / "delegation-worktrees"):
        return True
    # Старые smoke-серверы писали историю в общую папку CLI. Свою историю
    # тестовый сервер по-прежнему видит в рамках собственного DATA_DIR.
    run = workspace.parent
    return (workspace.name == "project" and run != data_dir.parent
            and run.parent in (Path(tempfile.gettempdir()), data_dir)
            and re.fullmatch(r"(agents|delegation)-smoke-[\w-]+", run.name) is not None)


def _cwd_from_file(sid: str) -> str | None:
    if sid in _cache:
        return _cache[sid]
    cwd = None
    for path in _get_projects_dir().glob(f"*/{sid}.jsonl"):
        try:
            with path.open(encoding="utf-8", errors="replace") as f:
                for line in f:
                    if '"cwd"' not in line:
                        continue
                    try:
                        cwd = json.loads(line).get("cwd")
                    except ValueError:
                        continue
                    if cwd:
                        break
        except OSError:
            continue
        if cwd:
            break
    if cwd:  # не кешируем неудачу: файл мог ещё не дописаться
        _cache[sid] = cwd
        log.info("Сессия %s: папка %s взята из файла (SDK её не нашёл)", sid, cwd)
    return cwd


def _fix(info: sdk.SDKSessionInfo | None) -> sdk.SDKSessionInfo | None:
    if info is None or info.cwd:
        return info
    cwd = _cwd_from_file(info.session_id)
    if not cwd:
        return info
    try:
        return dataclasses.replace(info, cwd=cwd)
    except TypeError:
        info.cwd = cwd
        return info


def get_session_info(sid: str) -> sdk.SDKSessionInfo | None:
    return _fix(sdk.get_session_info(sid))


def list_sessions(directory: str | None = None, limit: int | None = None) -> list[sdk.SDKSessionInfo]:
    return [_fix(s) for s in sdk.list_sessions(directory, limit)]  # type: ignore[misc]
