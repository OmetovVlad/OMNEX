"""Версии истории для кэша подписки клиента по WebSocket.

Клиент хранит копию последнего снимка в IndexedDB и при повторном входе чата шлёт
{op:'subscribe', sid, cache:{count, version, previous}}, где version — хеш всей его истории,
previous — хеш без последнего элемента (последний элемент мог дописываться или быть заменён).
Здесь за один проход считаются SHA256 канонического JSON префиксов элементов (с media-ссылками,
заменёнными на omnex-media-ключи), digest сохраняется на границах count, count-1, len, len-1;
база подтверждается строго совпадением digest[count]==version или digest[count-1]==previous,
baseCount=0 всегда даёт baseVersion='', при промахе возвращается полный ответ. seq события из
расчёта версий исключены — параметры клиента проверяются по типам, кривой ввод означает промах.
Функции изолированные и чистые: входные элементы и снимок не мутируются, возвращаемые копии новые.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

MEDIA_PREFIX = "omnex-media:"


def media_key(src: str) -> str:
    """Ссылка картинки в снимке: вся строка «omnex-media:<sha256 исходной data:image/>»."""
    return MEDIA_PREFIX + hashlib.sha256(src.encode("utf-8")).hexdigest()


def _stable_json(item: Any) -> str:
    """Каноническая запись элемента: ключи отсортированы, лишних пробелов нет."""
    return json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _canonical(items: list[Any]) -> tuple[list[dict], dict[str, str]]:
    """Копии элементов с заменёнными media-ссылками и карта исходных строк по ключам."""
    collected: dict[str, str] = {}
    canon: list[dict] = []
    for item in items:
        clone = dict(item) if isinstance(item, dict) else item
        srcs = item.get("media") if isinstance(item, dict) else None
        if isinstance(srcs, list):
            refs = []
            for src in srcs:
                if isinstance(src, str) and src.startswith("data:image/"):
                    key = media_key(src)
                    collected[key] = src
                    refs.append(key)
                else:
                    refs.append(src)
            clone["media"] = refs
        canon.append(clone)
    return canon, collected


def _cache_params(cache: Any) -> tuple[int, str, str] | None:
    """Проверенные параметры клиента или None при кривом вводе (тогда ответ всегда полный)."""
    if not isinstance(cache, dict):
        return None
    count, version, previous = cache.get("count"), cache.get("version"), cache.get("previous")
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        return None
    if not isinstance(version, str) or not isinstance(previous, str):
        return None
    return count, version, previous


def cached_snapshot(
    items: list[dict] | None, cache: dict | None
) -> tuple[list[dict], dict[str, Any], dict[str, str]]:
    """Разделить историю на подтверждённый префикс и суффикс для подписки с кэшем.

    Возвращает (суффикс элементов с заменёнными media, блок cache для снимка,
    ссылки картинок подключения: omnex-media-ключ → исходная строка data:image/. Ссылок
    собираются ВСЕ по всему каноническому снимку, включая пропущенный префикс: клиент мог
    удалить сохранённые картинки. Базу подтверждает только digest[count]==version или
    digest[count-1]==previous при положительном размере; baseCount=0 всегда даёт baseVersion=''.
    В tokens — настоящие token всех permission пропущенного префикса (в IndexedDB они пусты).
    В permissionIds — исходные id тех же permission по позициям в снимке: клиент пишет их в
    IndexedDB под маркерами 'cached-permission:<i>', поэтому восстанавливать токены приходится
    строго по позиции. Пустую карту не отдаём.
    """
    canon, collected = _canonical(items if isinstance(items, list) else [])
    total = len(canon)
    params = _cache_params(cache)
    claims: dict[int, str] = {}
    if params:
        count, version, previous = params
        claims = {b: h for b, h in ((count, version), (count - 1, previous)) if h}
        bounds = [count, count - 1, total, total - 1]
    else:
        bounds = [total, total - 1]
    targets = {bound for bound in bounds if 0 <= bound <= total}

    # Один проход: digest фиксируется до добавления очередного элемента и равен хешу префикса до него.
    digests: dict[int, str] = {}
    digest = hashlib.sha256()
    for position, item in enumerate(canon):
        if position in targets:
            digests[position] = digest.hexdigest()
        digest.update(_stable_json(item).encode("utf-8"))
        digest.update(b"\n")
    if total in targets:
        digests[total] = digest.hexdigest()

    base = next((length for length in sorted(claims, reverse=True)
                 if length in targets and digests[length] == claims[length]), 0)
    matched = digests[base] if base else ""

    tokens: dict[str, str] = {}
    permission_ids: dict[str, str] = {}
    for position, item in enumerate(canon[:base]):
        if isinstance(item, dict) and item.get("kind") == "permission":
            token, item_id = item.get("token"), item.get("id")
            if isinstance(token, str) and isinstance(item_id, str):
                tokens[item_id] = token
            # id нужен клиенту даже без токена: по позиции он снимает маркер кеша
            if isinstance(item_id, str):
                permission_ids[str(position)] = item_id

    block = {"baseCount": base, "baseVersion": matched, "version": digests[total],
             "previous": digests[total - 1] if total else "", "tokens": tokens}
    if permission_ids:
        block["permissionIds"] = permission_ids
    return canon[base:], block, dict(collected)