"""Настройки рабочего места, общие для всех устройств: порядок пунктов меню, ширины панелей, тема и т. п.

Браузер хранит копию в localStorage для мгновенного старта, а источник правды — этот файл. Значения —
строки, как в localStorage; None — настройку сбросили (на других устройствах она тоже сбрасывается,
а не возвращается из их старой копии).
"""
from __future__ import annotations

import asyncio
import re
import threading
from pathlib import Path
from typing import Callable

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .accounts import read_json, save_json

KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9:._-]{0,63}")
MAX_KEYS = 128
MAX_VALUE = 1024 * 1024  # установленные темы со своими иконками — самое большое значение
MAX_TOTAL = 4 * 1024 * 1024

router = APIRouter(prefix="/api/ui-prefs")


class UiPrefs:
    def __init__(self, data_dir: Path):
        self.path = data_dir / "ui-prefs.json"
        self.lock = threading.Lock()
        raw = read_json(self.path, {})
        self.values: dict[str, str | None] = {
            key: value for key, value in (raw.items() if isinstance(raw, dict) else [])
            if isinstance(key, str) and KEY.fullmatch(key) and (value is None or isinstance(value, str))
        }

    def public(self) -> dict[str, str | None]:
        return dict(self.values)

    def update(self, changes: dict[str, str | None]) -> dict[str, str | None]:
        """Записать изменения; вернуть только те, что действительно поменялись."""
        for key, value in changes.items():
            if not KEY.fullmatch(key):
                raise ValueError(f"Неверное имя настройки: {key[:80]}")
            if value is not None and len(value.encode()) > MAX_VALUE:
                raise ValueError(f"Настройка {key} слишком большая")
        with self.lock:
            values = {**self.values, **changes}
            if len(values) > MAX_KEYS:
                raise ValueError("Слишком много настроек")
            if sum(len(k) + len((v or "").encode()) for k, v in values.items()) > MAX_TOTAL:
                raise ValueError("Настройки занимают слишком много места")
            changed = {key: value for key, value in changes.items() if self.values.get(key, ...) != value}
            if changed:
                save_json(self.path, values)
                self.values = values
        return changed


_store: UiPrefs | None = None
_publish: Callable[[dict], None] = lambda message: None


def configure(data_dir: Path, publish: Callable[[dict], None]) -> UiPrefs:
    global _store, _publish
    _store, _publish = UiPrefs(data_dir), publish
    return _store


def public() -> dict[str, str | None]:
    return _store.public() if _store else {}


class Changes(BaseModel):
    values: dict[str, str | None] = Field(max_length=MAX_KEYS)
    origin: str = Field(default="", max_length=64)  # вкладка-источник: своё эхо она пропускает


@router.get("")
def read() -> dict[str, str | None]:
    return public()


@router.patch("")
async def write(body: Changes) -> dict:
    if not _store:
        raise HTTPException(503, "Настройки ещё не готовы")
    try:
        changed = await asyncio.to_thread(_store.update, body.values)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except OSError:
        raise HTTPException(500, "Не удалось сохранить настройки") from None
    if changed:
        _publish({"type": "ui_prefs", "values": changed, "origin": body.origin})
    return {"changed": sorted(changed)}
