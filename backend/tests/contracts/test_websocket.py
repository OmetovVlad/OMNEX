import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
from starlette.websockets import WebSocketDisconnect

from app.browser import BrowserError


def authenticate(client, ws, **params):
    ws.send_json({"op": "auth", "token": client.headers["authorization"].split()[1], **params})


@pytest.fixture
def chat(client, state, monkeypatch):
    monkeypatch.setattr(state.updater, "check_on_open", Mock())
    with client.websocket_connect("/api/ws") as ws:
        authenticate(client, ws)
        hello = ws.receive_json()
        assert hello["type"] == "hello"
        assert hello["running"] == []
        assert hello["uiPrefs"] == state.preferences.public()
        assert ws.receive_json() == state.updater.public()
        yield ws


@pytest.mark.parametrize("url,code", [("/api/ws", 4401), ("/api/browser/ws", 4403)])
def test_bad_origin_and_invalid_token(client, url, code):
    with pytest.raises(WebSocketDisconnect) as error:
        with client.websocket_connect(url, headers={"origin": "https://unknown.invalid"}):
            pytest.fail("unexpected connection")
    assert error.value.code == code
    with client.websocket_connect(url) as ws:
        ws.send_json({"op": "auth", "token": "invalid"})
        with pytest.raises(WebSocketDisconnect) as error:
            ws.receive_json()
        assert error.value.code == 4401


def test_message_normalization(chat, state, project_dir, monkeypatch):
    send = AsyncMock()
    monkeypatch.setattr(state.mgr, "send", send)
    path = project_dir / "file.txt"
    path.write_bytes(b"one")
    images = [{"media_type": "image/png", "data": "YWJj"}]
    chat.send_json(
        {
            "op": "send",
            "sid": "s",
            "text": "  hello  ",
            "cwd": str(project_dir),
            "engine": "api",
            "images": images,
            "files": [{"path": str(path), "size": 42}],
            "skillMentions": ["my-skill", "../hidden", 5, "my-skill", "next"],
        }
    )
    chat.send_json({"op": "ping"})
    assert chat.receive_json() == {"type": "pong"}
    send.assert_awaited_once_with(
        "s",
        "hello",
        str(project_dir),
        images,
        [{"path": str(path), "name": "file.txt", "size": 3}],
        engine="api",
        skill_mentions=["my-skill", "next"],
    )


def test_invalid_messages_keep_connection_open(chat, state, monkeypatch, tmp_path):
    send = AsyncMock()
    monkeypatch.setattr(state.mgr, "send", send)
    cases = [
        ({"sid": None}, "сессия"),
        ({"text": "  "}, "Пустое"),
        ({"engine": "unknown"}, "агент"),
        ({"images": [{}] * 11}, "10"),
        ({"images": [5]}, "изображение"),
        ({"images": [{"media_type": "text/plain", "data": "x"}]}, "формат"),
        ({"images": [{"media_type": "image/png", "data": "!"}]}, "Повреждённая"),
        ({"files": [{}] * 21}, "20"),
        ({"files": ["x"]}, "вложение"),
        ({"files": [{"path": str(tmp_path / "missing")}]}, "не найден"),
        ({"op": "queue_cancel"}, "Не указано"),
        ({"op": "queue_send_now"}, "Не указано"),
        ({"op": "queue_cancel", "id": "gone"}, "не в очереди"),
        ({"op": "queue_send_now", "id": "gone"}, "не в очереди"),
        ({"op": "permission", "choice": "yes"}, "ответ"),
        ({"op": "permission", "choice": "allow", "token": "gone"}, "неактуален"),
        ({"op": "unknown"}, "операция"),
    ]
    for req, (fields, reason) in enumerate(cases):
        chat.send_json({"op": "send", "sid": "s", "text": "test", "req": req, **fields})
        chat.send_json({"op": "ping"})
        reply = chat.receive_json()
        assert (reply["type"], reply["req"]) == ("error", req)
        assert reason in reply["text"]
        assert chat.receive_json() == {"type": "pong"}
    send.assert_not_awaited()


def test_session_commands(chat, state, monkeypatch):
    mgr = state.mgr
    for name in ("subscribe", "stop", "set_prefs", "send_queued_now"):
        monkeypatch.setattr(mgr, name, AsyncMock(return_value=True))
    for name in ("unsubscribe", "cancel_queued", "resolve"):
        monkeypatch.setattr(mgr, name, Mock(return_value=True))
    for command in [
        {"op": "subscribe", "cwd": "dir"},
        {"op": "prefs", "model": "m", "mode": "ask", "effort": "high", "orchestrator": True},
        {"op": "permission", "choice": "deny", "message": "no", "token": "t"},
        {"op": "queue_cancel", "id": "old"},
        {"op": "queue_send_now", "id": "new"},
        {"op": "stop"},
        {"op": "unsubscribe"},
        {"op": "ping"},
    ]:
        chat.send_json({"sid": "s", **command})
    assert chat.receive_json() == {"type": "pong"}
    conn = mgr.subscribe.await_args.args[0]
    mgr.subscribe.assert_awaited_once_with(conn, "s", "dir")
    mgr.unsubscribe.assert_called_once_with(conn, "s")
    mgr.set_prefs.assert_awaited_once_with("s", "m", "ask", "high", True)
    mgr.resolve.assert_called_once_with("s", "t", "deny", "no", None)
    mgr.cancel_queued.assert_called_once_with("s", "old")
    mgr.send_queued_now.assert_awaited_once_with("s", "new")
    mgr.stop.assert_awaited_once_with("s")


def test_browser_commands_and_disconnect(client, state, monkeypatch):
    browser = state.browser
    for name in ("action", "activity", "control", "unsubscribe"):
        monkeypatch.setattr(browser, name, AsyncMock())
    monkeypatch.setattr(browser, "subscribe", AsyncMock(return_value=asyncio.Queue()))
    with client.websocket_connect("/api/browser/ws") as ws:
        authenticate(client, ws, lane="test")
        for req, op in enumerate(["control", "activity", "action", "ping"]):
            ws.send_json({"op": op, "take": True, "command": {"action": "tabs"}, "req": req})
            if op == "ping":
                assert ws.receive_json() == {"type": "pong"}
            assert ws.receive_json() == {"type": "ack", "req": req}
        ws.send_json({"op": "other", "req": 5})
        reply = ws.receive_json()
        assert (reply["type"], reply["req"]) == ("error", 5)
    viewer, lane = browser.subscribe.await_args.args
    assert lane == "test"
    browser.control.assert_awaited_once_with(viewer, True)
    browser.activity.assert_awaited_once_with(viewer)
    browser.action.assert_awaited_once_with({"action": "tabs"}, viewer=viewer)
    browser.unsubscribe.assert_awaited_once_with(viewer)


def test_browser_limit(client, state, monkeypatch):
    monkeypatch.setattr(
        state.browser, "subscribe", AsyncMock(side_effect=BrowserError("windows_full", "busy"))
    )
    with client.websocket_connect("/api/browser/ws") as ws:
        authenticate(client, ws)
        assert ws.receive_json() == {"type": "error", "code": "windows_full", "text": "busy"}
        with pytest.raises(WebSocketDisconnect) as error:
            ws.receive_json()
        assert error.value.code == 4409


@pytest.mark.parametrize("route,telegram", [("ws", False), ("telegram/ws", True)])
def test_terminal_mode(client, state, monkeypatch, route, telegram):
    async def connect(websocket, cfg, telegram=False):
        assert cfg is state.cfg
        await websocket.accept()
        await websocket.send_json({"telegram": telegram})
        await websocket.close()

    monkeypatch.setattr(state.terminal, "connect", connect)
    with client.websocket_connect("/api/terminal/" + route) as ws:
        assert ws.receive_json() == {"telegram": telegram}
