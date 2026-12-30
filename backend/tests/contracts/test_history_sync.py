"""Версии истории чата: хеши префиксов, суффикс снимка и доставка картинок по подписке.

Тесты изолированные: только синтетические элементы и упрощённый Manager без тяжёлой инициализации.
"""

import asyncio
import copy
import hashlib
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.api.websocket import handle
from app.runner import Conn, Manager
from app.runtime.events import SessionEvents
from app.services.history_sync import MEDIA_PREFIX, cached_snapshot, media_key

IMG = "data:image/png;base64," + "QUJD" * 8


def text(i, content="ответ"):
    return {"kind": "text", "id": f"t{i}", "text": f"{content} {i}"}


def user(i, *medias):
    return {"kind": "user", "id": f"u{i}", "text": f"вопрос {i}", "images": len(medias), "media": list(medias)}


def permission(i, token):
    return {"kind": "permission", "id": f"p{i}", "token": token, "tool": "Bash", "input": {},
            "title": "запуск", "reason": "", "can_always": False, "state": "pending"}


def reference(items):
    """Блок cache без параметров клиента: version и previous этой истории."""
    return cached_snapshot(items, {})[1]


class FakeChat:
    def __init__(self, sid, items):
        self.sid, self.items = sid, items
        self.data = {"cwd": "/tmp/chat"}

    def snapshot(self):
        return {"type": "snapshot", "sid": self.sid, "cwd": self.data["cwd"], "items": copy.deepcopy(self.items),
                "engine": "claude", "unified": True, "seq": 12, "state": {"running": False}}


def bare_manager(chat_getter):
    """Manager только с теми частями, что нужны ветке чата в subscribe."""
    mgr = object.__new__(Manager)
    mgr.events = SessionEvents()
    mgr.workers = {}
    mgr.agents = SimpleNamespace(snapshot=AsyncMock(return_value={"type": "agents", "sid": "chat"}))
    mgr.conversations = SimpleNamespace(get=chat_getter)
    mgr.cfg = SimpleNamespace(path_allowed=lambda path: True)
    return mgr


# --- чистая функция версий ---


def test_first_entry_returns_full_history_and_replaces_media():
    items = [text(1), user(1, IMG)]
    suffix, block, media = cached_snapshot(items, {})
    assert (block["baseCount"], block["baseVersion"]) == (0, "")
    assert len(suffix) == 2
    assert suffix[1]["media"] == [media_key(IMG)]
    assert media == {media_key(IMG): IMG}
    assert block["tokens"] == {}
    assert items[1]["media"] == [IMG]  # исходные элементы не мутируются
    again = cached_snapshot(copy.deepcopy(items), {})[1]
    assert (again["version"], again["previous"]) == (block["version"], block["previous"])


def test_previous_equals_version_of_history_without_last_item():
    items = [text(1), text(2), text(3)]
    assert reference(items)["previous"] == reference(items[:2])["version"]


def test_confirmed_history_sends_nothing_and_keeps_permission_tokens():
    items = [text(1), permission(1, "tok-1"), user(2, IMG)]
    ref = reference(items)
    params = {"count": 3, "version": ref["version"], "previous": ref["previous"]}
    suffix, block, media = cached_snapshot(items, params)
    assert suffix == []
    assert (block["baseCount"], block["baseVersion"]) == (3, params["version"])
    assert block["version"] == ref["version"]
    assert block["tokens"] == {"p1": "tok-1"}  # в IndexedDB токены пусты — сервер отдаёт настоящие
    assert media == {media_key(IMG): IMG}  # ссылки по всему снимку, даже если картинка в пропущенном префиксе


# --- исходные id разрешений для маркеров кеша ('cached-permission:<i>' на клиенте) ---


def confirm_items(items, count):
    """Параметры клиента, подтверждающие префикс длиной count."""
    ref = reference(items[:count]) if count else None
    return {"count": count, "version": ref["version"] if ref else "",
            "previous": ref["previous"] if ref else ""}


def test_permission_ids_map_whole_prefix_positions_to_original_ids():
    items = [permission(1, "tok-1"), text(2), permission(2, "tok-2"), user(3, IMG), permission(3, "tok-3")]
    _, block, _ = cached_snapshot(items, confirm_items(items, len(items)))
    # позиции — индексы во всём списке, отсчёт с нуля; карты токенов прежние
    assert block["tokens"] == {"p1": "tok-1", "p2": "tok-2", "p3": "tok-3"}
    assert block["permissionIds"] == {"0": "p1", "2": "p2", "4": "p3"}


def test_composite_id_with_token_maps_position_to_original_id():
    perm = {"kind": "permission", "id": "req-tok-9b3f-7", "token": "tok-9b3f", "tool": "Bash",
            "input": {}, "title": "запуск", "reason": "", "can_always": False, "state": "pending"}
    items = [text(1), perm]
    _, block, _ = cached_snapshot(items, confirm_items(items, 2))
    assert block["tokens"] == {"req-tok-9b3f-7": "tok-9b3f"}  # ключом остаётся исходный составной id
    assert block["permissionIds"] == {"1": "req-tok-9b3f-7"}


def test_previous_confirmation_stops_one_item_before_end():
    # граница префикса: по previous последний элемент уходит в суффикс со своим разрешением
    items = [text(1), permission(1, "tok-1"), permission(2, "tok-2")]
    ref = reference(items)
    params = {"count": 3, "version": "", "previous": ref["previous"]}
    suffix, block, _ = cached_snapshot(items, params)
    assert (block["baseCount"], block["baseVersion"]) == (2, ref["previous"])
    assert block["permissionIds"] == {"1": "p1"}  # разрешение суффикса не маппится
    assert [item["id"] for item in suffix] == ["p2"]


def test_empty_or_full_response_omits_permission_ids():
    # без подтверждённого префикса карта не нужна и не отдаётся
    suffix, block, _ = cached_snapshot([permission(1, "tok-1")], {})
    assert len(suffix) == 1
    assert "permissionIds" not in block
    suffix, block, _ = cached_snapshot([], confirm_items([], 0))
    assert suffix == [] and "permissionIds" not in block


def test_appended_items_arrive_as_suffix():
    old = [text(1), text(2)]
    ref = reference(old)
    params = {"count": 2, "version": ref["version"], "previous": ref["previous"]}
    suffix, block, _ = cached_snapshot(old + [text(3, "новый")], params)
    assert [item["id"] for item in suffix] == ["t3"]
    assert (block["baseCount"], block["baseVersion"]) == (2, ref["version"])


def test_edited_last_item_falls_back_to_previous_hash():
    old = [text(1), {"kind": "text", "id": "t2", "text": "старый ответ"}]
    ref = reference(old)
    params = {"count": 2, "version": ref["version"], "previous": ref["previous"]}
    changed = old[:1] + [{"kind": "text", "id": "t2", "text": "переписанный ответ"}]
    suffix, block, _ = cached_snapshot(changed, params)
    assert block["baseCount"] == 1
    assert block["baseVersion"] == ref["previous"]
    assert [item["text"] for item in suffix] == ["переписанный ответ"]


def test_changed_head_returns_full_history():
    old = [text(1), text(2)]
    ref = reference(old)
    params = {"count": 2, "version": ref["version"], "previous": ref["previous"]}
    changed = [{"kind": "text", "id": "t1", "text": "другое начало"}, text(2)]
    suffix, block, _ = cached_snapshot(changed, params)
    assert (block["baseCount"], block["baseVersion"]) == (0, "")
    assert len(suffix) == 2


def test_untrusted_seq_and_extra_fields_do_not_affect_confirmation():
    items = [text(1)]
    params = {"count": 1, "version": reference(items)["version"], "previous": "", "seq": 99, "cwd": "/x"}
    _, block, _ = cached_snapshot(items, params)
    assert block["baseCount"] == 1  # решение только по хешам элементов, seq игнорируется


def test_empty_history_hashes_are_stable():
    suffix, block, media = cached_snapshot([], {})
    assert (suffix, media) == ([], {})
    assert block["previous"] == ""
    assert block["version"] == hashlib.sha256().hexdigest()
    params = {"count": 0, "version": block["version"], "previous": ""}
    suffix, block, _ = cached_snapshot([], params)
    assert suffix == []
    assert (block["baseCount"], block["baseVersion"]) == (0, "")  # нулевая база всегда с пустым хешем


@pytest.mark.parametrize("cache", [None, [], 5, "кэш", {}, {"count": "1"}, {"count": True}, {"count": -1},
                                   {"count": 1.0}, {"count": 1, "version": 7}, {"count": 1},
                                   {"count": 1, "version": "v", "previous": None}, {"version": "v", "previous": "p"}])
def test_broken_cache_input_yields_full_response(cache):
    items = [text(1), user(1, IMG)]
    suffix, block, media = cached_snapshot(items, cache)
    assert (block["baseCount"], block["baseVersion"]) == (0, "")
    assert len(suffix) == 2
    assert suffix[1]["media"] == [media_key(IMG)]  # подписка с кэшем всегда получает ссылки вместо DATA
    assert media == {media_key(IMG): IMG}
    assert items[1]["media"] == [IMG]


def test_non_image_data_urls_stay_untouched():
    odd = "data:text/plain;base64,QUJD"
    item = {"kind": "user", "id": "u1", "text": "т", "images": 0, "media": [odd]}
    suffix, _, media = cached_snapshot([item], {})
    assert suffix[0]["media"] == [odd]
    assert media == {}


# --- поведение подписок и Per-Conn media ---


def test_old_client_subscribe_stays_unchanged():
    items = [text(1), user(1, IMG)]
    mgr = bare_manager(lambda sid: FakeChat("chat", items))
    conn = Conn()
    mgr.connect(conn)
    asyncio.run(mgr.subscribe(conn, "chat"))
    snap = conn.queue.get_nowait()
    assert "cache" not in snap
    assert snap["items"][1]["media"] == [IMG]  # старым клиентам — настоящие DATA-строки
    assert conn.media == {}
    assert mgr.chat_media(conn, "chat", media_key(IMG)) is None


def test_cached_subscriptions_keep_media_separate_per_connection():
    items = [text(1), user(1, IMG), permission(2, "tok")]
    mgr = bare_manager(lambda sid: FakeChat("chat", items))
    conn_a = Conn()  # первый вход: вся история целиком
    conn_b = Conn()  # подтвердил всё: суффикс пуст, картинок нет
    ref = reference(items)
    params = {"count": len(items), "version": ref["version"], "previous": ref["previous"]}

    async def run():
        await mgr.subscribe(conn_a, "chat", cache={})
        await mgr.subscribe(conn_b, "chat", cache=params)

    asyncio.run(run())
    snap_a, snap_b = conn_a.queue.get_nowait(), conn_b.queue.get_nowait()
    assert snap_a["cache"]["baseCount"] == 0
    assert snap_a["items"][1]["media"] == [media_key(IMG)]
    assert conn_a.media["chat"] == {media_key(IMG): IMG}
    # Подтверждённая подписка не получила суффикс, но свои ссылки на все картинки снимка сохранила.
    assert snap_b["cache"]["baseCount"] == 3
    assert snap_b["items"] == []
    assert conn_b.media["chat"] == {media_key(IMG): IMG}
    conn_a.media["chat"].clear()  # карты подключений независимы
    assert conn_b.media["chat"] == {media_key(IMG): IMG}
    assert mgr.chat_media(conn_a, "chat", media_key(IMG)) is None
    assert mgr.chat_media(conn_b, "chat", media_key(IMG)) == IMG


def test_resubscribe_replaces_media_links():
    chat = FakeChat("chat", [user(1, IMG)])
    mgr = bare_manager(lambda sid: chat)
    conn = Conn()

    async def run():
        await mgr.subscribe(conn, "chat", cache={})
        await mgr.subscribe(conn, "chat", cache={})  # замена снимка — прежние ссылки убираются

    asyncio.run(run())
    assert conn.media["chat"] == {media_key(IMG): IMG}


def test_unsubscribe_and_disconnect_clear_media():
    mgr = bare_manager(lambda sid: FakeChat("chat", [user(1, IMG)]))
    conn = Conn()
    mgr.connect(conn)
    asyncio.run(mgr.subscribe(conn, "chat", cache={}))
    assert conn.media["chat"]
    mgr.unsubscribe(conn, "chat")
    assert (conn.media, conn.subs) == ({}, set())
    asyncio.run(mgr.subscribe(conn, "chat", cache={}))
    mgr.disconnect(conn)
    assert conn.media == {}


def test_chat_media_requires_active_subscription_and_known_key():
    mgr = bare_manager(lambda sid: FakeChat("chat", [user(1, IMG)]))
    conn = Conn()
    key = media_key(IMG)
    asyncio.run(mgr.subscribe(conn, "chat", cache={}))
    assert mgr.chat_media(conn, "chat", key) == IMG
    assert mgr.chat_media(conn, "chat", MEDIA_PREFIX + "нет") is None
    assert mgr.chat_media(conn, "другой", key) is None
    assert mgr.chat_media(conn, "chat", None) is None
    assert mgr.chat_media(conn, "chat", 5) is None


def test_deleted_chat_answers_cache_denied_only_for_cached_subscription():
    def deleted(sid):
        raise ValueError("Чат удалён")

    mgr = bare_manager(deleted)
    conn = Conn()
    asyncio.run(mgr.subscribe(conn, "x", cache={"count": 0, "version": "", "previous": ""}))
    assert conn.queue.get_nowait() == {"type": "cache_denied", "sid": "x", "text": "Чат удалён"}
    with pytest.raises(ValueError, match="Чат удалён"):
        asyncio.run(mgr.subscribe(conn, "x"))


def test_forbidden_folder_still_enforced_and_reports_cache_denied():
    mgr = bare_manager(lambda sid: FakeChat("chat", []))
    mgr.cfg.path_allowed = lambda path: False
    conn = Conn()
    asyncio.run(mgr.subscribe(conn, "chat", cache={}))
    reply = conn.queue.get_nowait()
    assert (reply["type"], reply["sid"]) == ("cache_denied", "chat")
    assert reply["text"] == "Папка проекта не разрешена"
    with pytest.raises(ValueError, match="Папка проекта"):
        asyncio.run(mgr.subscribe(conn, "chat"))


def test_fully_confirmed_resubscribe_keeps_media_delivery_for_same_key():
    items = [text(1), user(1, IMG)]
    ref = reference(items)
    params = {"count": 2, "version": ref["version"], "previous": ref["previous"]}
    mgr = bare_manager(lambda sid: FakeChat("chat", items))
    conn = Conn()
    asyncio.run(mgr.subscribe(conn, "chat", cache=params))
    assert conn.queue.get_nowait()["items"] == []
    key = media_key(IMG)
    assert mgr.chat_media(conn, "chat", key) == IMG  # клиент отдал кэш картинок — выдача работает


def test_cache_denied_detaches_previous_subscription_and_clears_media():
    chat = FakeChat("chat", [user(1, IMG)])
    mgr = bare_manager(lambda sid: chat)
    conn = Conn()
    asyncio.run(mgr.subscribe(conn, "chat", cache={}))
    assert conn.queue.get_nowait()["type"] == "snapshot"
    assert conn.queue.get_nowait()["type"] == "agents"
    assert conn.media["chat"] and conn.subs == {"chat"}
    mgr.conversations.get = Mock(side_effect=ValueError("Чат удалён"))
    asyncio.run(mgr.subscribe(conn, "chat", cache={}))
    assert conn.queue.get_nowait() == {"type": "cache_denied", "sid": "chat", "text": "Чат удалён"}
    assert (conn.subs, conn.media) == (set(), {})


def test_plain_subscribe_replaces_cached_media():
    chat = FakeChat("chat", [user(1, IMG)])
    mgr = bare_manager(lambda sid: chat)
    conn = Conn()
    asyncio.run(mgr.subscribe(conn, "chat", cache={}))
    assert conn.queue.get_nowait()["cache"]["baseCount"] == 0
    conn.queue.get_nowait()  # снимок исполнителей после снимка чата
    asyncio.run(mgr.subscribe(conn, "chat"))  # обычный снимок: настоящие DATA-строки, старых ссылок нет
    snap = conn.queue.get_nowait()
    assert "cache" not in snap
    assert snap["items"][0]["media"] == [IMG]
    assert conn.media == {}


def test_chat_deleted_during_agents_snapshot_is_not_delivered():
    chat = FakeChat("chat", [text(1)])
    mgr = bare_manager(lambda sid: chat)

    async def slow(_sid):
        chat.data["deleted"] = True
        return {"type": "agents", "sid": "chat"}

    mgr.agents.snapshot = AsyncMock(side_effect=slow)
    conn = Conn()
    asyncio.run(mgr.subscribe(conn, "chat", cache={}))
    assert conn.queue.get_nowait() == {"type": "cache_denied", "sid": "chat", "text": "Чат удалён"}
    with pytest.raises(ValueError, match="Чат удалён"):
        asyncio.run(mgr.subscribe(conn, "chat"))  # без кэша прежняя ошибка сохранена


def test_no_event_loss_for_plain_and_cached_subscriptions():
    items = [text(1)]
    ref = reference(items)
    chat = FakeChat("chat", items)
    mgr = bare_manager(lambda sid: chat)
    plain, cached = Conn(), Conn()

    async def run():
        await mgr.subscribe(plain, "chat")
        await mgr.subscribe(cached, "chat", cache={"count": 1, "version": ref["version"], "previous": ""})

    asyncio.run(run())
    assert plain.queue.get_nowait()["type"] == "snapshot"
    plain.queue.get_nowait()  # агенты
    assert cached.queue.get_nowait()["cache"]["baseCount"] == 1
    cached.queue.get_nowait()  # агенты
    message = {"type": "event", "sid": "chat", "seq": 3, "ev": {"op": "state"}}
    mgr.events.publish("chat", message)
    assert plain.queue.get_nowait() == message
    assert cached.queue.get_nowait() == message


def test_websocket_routes_old_subscribe_cached_subscribe_and_chat_media():
    conn = Conn()
    mgr = Mock()
    mgr.subscribe = AsyncMock()
    mgr.chat_media = Mock(return_value=None)
    asyncio.run(handle(None, mgr, conn, {"op": "subscribe", "sid": "s", "cwd": "dir"}))
    mgr.subscribe.assert_awaited_once_with(conn, "s", "dir")  # старый вызов без cache
    asyncio.run(handle(None, mgr, conn, {"op": "subscribe", "sid": "s", "cache": {"count": 0}}))
    mgr.subscribe.assert_awaited_with(conn, "s", None, cache={"count": 0})
    asyncio.run(handle(None, mgr, conn, {"op": "chat_media", "sid": "s", "key": "omnex-media:x"}))
    assert conn.queue.get_nowait() == {"type": "chat_media", "sid": "s", "key": "omnex-media:x", "src": None}
    asyncio.run(handle(None, mgr, conn, {"op": "chat_media", "sid": "s"}))
    assert conn.queue.get_nowait() == {"type": "chat_media", "sid": "s", "key": None, "src": None}