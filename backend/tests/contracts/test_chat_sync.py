"""Контракт GET /api/sessions?sync=1: версия по содержимому, дельты, старый формат."""

import asyncio
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app import sessinfo
from app.main import create_app
from app.services.chat_sync import ChatSync


@pytest.fixture(autouse=True)
def no_native_claude_sessions(monkeypatch):
    # Нативные сессии Claude читаются из глобальной папки CLI — в тестах их нет.
    monkeypatch.setattr(sessinfo, "list_sessions", lambda directory=None, limit=None: [])


def _add_chat(state, project_dir, sid, title, updated):
    chat = state.mgr.conversations.create(
        sid, str(project_dir), "claude", items=[{"id": f"{sid}-msg", "kind": "user", "text": "задача"}]
    )
    chat.data["title"] = title
    chat.data["updated"] = updated
    chat.save()
    return chat


def _sync(client, since=None, prefix="/api"):
    params = {"sync": "1"}
    if since is not None:
        params["since"] = since
    response = client.get(f"{prefix}/sessions", params=params)
    assert response.status_code == 200
    return response.json()


def test_first_request_returns_full_list(client, state, project_dir):
    _add_chat(state, project_dir, "chat-one", "Первый", 100)
    _add_chat(state, project_dir, "chat-two", "Второй", 200)
    body = _sync(client)
    assert set(body) == {"version", "sessions"}
    assert [row["id"] for row in body["sessions"]] == ["chat-two", "chat-one"]
    assert len(body["version"]) == 64


def test_unchanged_list_returns_empty_delta(client, state, project_dir):
    _add_chat(state, project_dir, "chat-one", "Первый", 100)
    version = _sync(client)["version"]
    body = _sync(client, since=version)
    assert body == {"version": version, "changed": [], "removed": []}


def test_rename_without_updated_change_is_reported(client, state, project_dir):
    chat = _add_chat(state, project_dir, "chat-one", "Первый", 100)
    version = _sync(client)["version"]
    chat.data["title"] = "Новый заголовок"  # updated не трогаем
    chat.save()
    body = _sync(client, since=version)
    assert body["version"] != version
    assert [row["id"] for row in body["changed"]] == ["chat-one"]
    assert body["changed"][0]["title"] == "Новый заголовок"
    assert body["changed"][0]["updated"] == 100
    assert body["removed"] == []
    assert "order" not in body


def test_reorder_returns_order(client, state, project_dir):
    _add_chat(state, project_dir, "chat-one", "Первый", 100)
    _add_chat(state, project_dir, "chat-two", "Второй", 200)
    version = _sync(client)["version"]
    chats = state.mgr.conversations.chats
    chats["chat-one"].data["updated"] = 300
    chats["chat-two"].data["updated"] = 50
    chats["chat-one"].save()
    chats["chat-two"].save()
    body = _sync(client, since=version)
    assert body["order"] == ["chat-one", "chat-two"]
    assert {row["id"] for row in body["changed"]} == {"chat-one", "chat-two"}
    assert body["removed"] == []


def test_deleted_chat_reports_removed_id(client, state, project_dir):
    _add_chat(state, project_dir, "chat-one", "Первый", 100)
    _add_chat(state, project_dir, "chat-two", "Второй", 200)
    version = _sync(client)["version"]
    assert client.delete("/api/sessions/chat-one").json() == {"ok": True}
    body = _sync(client, since=version)
    assert body["removed"] == ["chat-one"]
    assert body["order"] == ["chat-two"]
    assert body["changed"] == []


def test_unknown_version_returns_full_answer(client, state, project_dir):
    _add_chat(state, project_dir, "chat-one", "Первый", 100)
    full = _sync(client)
    body = _sync(client, since="несуществующая-версия")
    assert body["version"] == full["version"]
    assert body["sessions"] == full["sessions"]


def test_lost_indexes_keep_deterministic_version(client, state, project_dir):
    _add_chat(state, project_dir, "chat-one", "Первый", 100)
    version = _sync(client)["version"]
    state.chat_sync._indexes.clear()  # эмуляция рестарта: индексы потеряны
    body = _sync(client, since=version)
    assert body == {"version": version, "changed": [], "removed": []}


def test_legacy_response_and_filters(client, state, project_dir):
    _add_chat(state, project_dir, "chat-one", "Первый", 100)
    body = client.get("/api/sessions").json()
    assert isinstance(body, list)
    assert [row["id"] for row in body] == ["chat-one"]
    limited = client.get("/api/sessions", params={"limit": 1}).json()
    assert isinstance(limited, list) and len(limited) == 1
    # При фильтрах sync игнорируется: чужие «удалённые» id клиенту не выдаём.
    ignored = client.get("/api/sessions", params={"sync": "1", "limit": 1}).json()
    assert isinstance(ignored, list)


def test_v1_prefix_has_same_contract(client, state, project_dir):
    _add_chat(state, project_dir, "chat-one", "Первый", 100)
    full = _sync(client, prefix="/api/v1")
    assert client.get("/api/v1/sessions").json() == full["sessions"]
    version = full["version"]
    again = _sync(client, since=version, prefix="/api/v1")
    assert again == {"version": version, "changed": [], "removed": []}


def test_sync_requires_auth(state):
    with closing(TestClient(create_app(state))) as anon:
        assert anon.get("/api/sessions", params={"sync": "1"}).status_code == 401
        assert anon.get("/api/v1/sessions", params={"sync": "1"}).status_code == 401


def test_concurrent_identical_requests_share_one_fetch():
    calls = 0

    async def fetch(*_args):
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.02)
        return [{"id": "a", "title": "я", "updated": 1}]

    sync = ChatSync(fetch)

    async def scenario():
        return await asyncio.gather(*(sync.rows(None, None, None) for _ in range(3)))

    results = asyncio.run(scenario())
    assert calls == 1
    assert all(result == results[0] for result in results)


def test_request_after_fetch_start_does_not_join_stale_assembly():
    gate = asyncio.Event()
    calls: list[int] = []

    async def fetch(*_args):
        # Каждый вызов видит снимок по своему номеру: старый результат отличим от свежего.
        number = len(calls) + 1
        calls.append(number)
        await gate.wait()
        return [{"id": "a", "title": f"снимок-{number}", "updated": number}]

    sync = ChatSync(fetch)

    async def scenario():
        first = asyncio.ensure_future(sync.rows(None, None, None))
        await asyncio.sleep(0)  # задача сборки началась (started=True), fetch ещё ждёт gate
        second = asyncio.ensure_future(sync.rows(None, None, None))
        await asyncio.sleep(0)
        gate.set()  # данные изменились между первым и вторым запросом
        return await asyncio.gather(first, second)

    results = asyncio.run(scenario())
    assert len(calls) == 2  # поздний запрос собрал сам, а не получил старый снимок
    assert results[1][0]["title"] == "снимок-2"


def test_version_deterministic_across_instances():
    rows = [{"id": "a", "title": "я", "updated": 1}, {"id": "b", "title": "b", "updated": 2}]

    async def fetch(*_args):
        return [dict(row) for row in rows]

    first = asyncio.run(ChatSync(fetch).delta(None))
    assert set(first) == {"version", "sessions"}
    restarted = asyncio.run(ChatSync(fetch).delta(since=first["version"]))
    assert restarted == {"version": first["version"], "changed": [], "removed": []}


def test_index_cache_is_bounded():
    holder = {"n": 0}

    async def fetch(*_args):
        holder["n"] += 1
        return [{"id": "a", "title": f"v{holder['n']}", "updated": holder["n"]}]

    async def scenario():
        sync = ChatSync(fetch)
        for _ in range(20):
            await sync.snapshot()
        return len(sync._indexes)

    assert asyncio.run(scenario()) <= 16
