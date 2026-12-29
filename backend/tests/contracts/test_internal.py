from unittest.mock import AsyncMock, Mock

import pytest


@pytest.mark.parametrize(
    "route,service,method", [("chat", "chat_files", "send"), ("chats", "chat_history", "query")]
)
def test_chat_bridge_requires_live_session_and_its_token(client, state, monkeypatch, route, service, method):
    bridge = getattr(state.mgr, service)
    call = Mock(return_value={"ok": True})
    monkeypatch.setattr(bridge, method, call)
    url = f"/api/{route}/agent"
    args = {"paths": ["one"], "caption": "hello"} if route == "chat" else {"action": "list"}

    def request(sid):
        return client.post(
            url, json={"sid": "s", **args}, headers={"authorization": "Bearer " + bridge.token(sid)}
        )

    assert request("another").status_code == 401
    assert request("s").status_code == 403
    call.assert_not_called()
    state.mgr.workers["s"] = object()
    assert request("s").json() == {"ok": True}
    if route == "chat":
        call.assert_called_once_with(["one"], "hello")
    else:
        call.assert_called_once_with("s", args)
    call.side_effect = ValueError("invalid")
    assert request("s").status_code == 400


@pytest.mark.parametrize("service,action", [("delegation", "list_workers"), ("team", "wait")])
def test_agent_token_is_session_specific(client, state, monkeypatch, service, action):
    bridge = getattr(state.mgr, service)
    call = AsyncMock(return_value={"ok": True})
    monkeypatch.setattr(bridge, "call", call)
    url = f"/api/{service}/agent"
    body = {"sid": "s", "action": action}
    headers = {"authorization": "Bearer " + bridge.token("s")}
    assert client.post(url, json=body).status_code == 401
    assert client.post(url, json={**body, "sid": "another"}, headers=headers).status_code == 401
    call.assert_not_awaited()
    assert client.post(url, json=body, headers=headers).json() == {"ok": True}
    call.assert_awaited_once()
    command = call.await_args.args[0]
    assert (command.sid, command.action) == ("s", action)
    call.side_effect = ValueError("invalid")
    assert client.post(url, json=body, headers=headers).status_code == 400
