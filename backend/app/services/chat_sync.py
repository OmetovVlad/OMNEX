"""HTTP-синхронизация списка чатов: версия по содержимому и дельты без содержимого в кеше."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections import OrderedDict
from collections.abc import Awaitable, Callable

_MAX_INDEXES = 16  # сколько последних снимков индекса id→hash держим в памяти


def _row_hash(row: dict) -> str:
    raw = json.dumps(row, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _version_of(index: list[tuple[str, str]]) -> str:
    joined = "\n".join(f"{sid}:{digest}" for sid, digest in index)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


class ChatSync:
    """Список чатов всегда строится реальным запросом к SessionQueryService.

    Одинаковые одновременные запросы, пришедшие до старта сборки, объединяются
    в одну in-flight задачу: они ждут её результат и не читают данные заново.
    Запросы, начатые уже после старта (например, sessions_changed), каждый
    собирают сами — иначе получили бы устаревший снимок.
    Версия детерминирована — вычислена из хешей всех полей записей упорядоченного
    списка, поэтому совпадает и после рестарта при том же содержимом. В памяти
    хранится только ограниченный LRU индексов id→hash (без содержимого) для дельт;
    содержимое нужно лишь последнего снимка — для строк изменённых записей.
    """

    def __init__(self, fetch: Callable[..., Awaitable[list[dict]]]) -> None:
        self._fetch = fetch
        self._inflight: dict[tuple, tuple[asyncio.Task[list[dict]], list[bool]]] = {}
        self._indexes: OrderedDict[str, list[tuple[str, str]]] = OrderedDict()

    async def rows(self, *args) -> list[dict]:
        """Реальные строки списка; одновременные вызовы до старта сборки ждут общую задачу."""
        key = tuple(args)
        box = self._inflight.get(key)
        if box is None or box[1][0]:
            started = [False]
            task = asyncio.create_task(self._guarded(key, args, started))
            self._inflight[key] = (task, started)
        else:
            task = box[0]
        return await asyncio.shield(task)

    async def _guarded(self, key: tuple, args: tuple, started: list[bool]) -> list[dict]:
        started[0] = True  # сборка началась: новые запросы уже не объединяем с этой задачей
        try:
            return await self._fetch(*args)
        finally:
            current = asyncio.current_task()
            if self._inflight.get(key, (None,))[0] is current:
                del self._inflight[key]

    async def snapshot(self) -> tuple[str, list[tuple[str, str]], list[dict]]:
        """Текущий снимок: версия, индекс id→hash и строки; индекс обновляется."""
        rows = await self.rows(None, None, None)
        index = [(str(row["id"]), _row_hash(row)) for row in rows]
        version = _version_of(index)
        self._indexes[version] = index
        self._indexes.move_to_end(version)
        while len(self._indexes) > _MAX_INDEXES:
            self._indexes.popitem(last=False)
        return version, index, rows

    async def delta(self, since: str | None) -> dict:
        """Полный ответ на первый запрос/промах, дельта — если база клиента известна."""
        version, index, rows = await self.snapshot()
        if not since:
            # Первый запрос — полный ответ.
            return {"version": version, "sessions": rows}
        if since == version:
            # Список не менялся — пустая дельта. Версия вычислена из содержимого,
            # поэтому ответ верен и после рестарта сервера.
            return {"version": version, "changed": [], "removed": []}
        old = self._indexes.get(since)
        if old is None:
            # Промах: другая, неизвестная серверу версия — полный ответ.
            return {"version": version, "sessions": rows}
        old_hashes = {sid: digest for sid, digest in old}
        changed = [row for row, (sid, digest) in zip(rows, index) if old_hashes.get(sid) != digest]
        new_order = [sid for sid, _ in index]
        present = set(new_order)  # множество id строится один раз; проверка удалений за O(1)
        removed = [sid for sid, _ in old if sid not in present]
        result: dict = {"version": version, "changed": changed, "removed": removed}
        # Порядок отдаём только когда состав или порядок изменились.
        if new_order != [sid for sid, _ in old]:
            result["order"] = new_order
        return result
