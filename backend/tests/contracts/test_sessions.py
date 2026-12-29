from unittest.mock import AsyncMock

import pytest


@pytest.fixture
def session(client, project_dir):
    created = client.post("/api/v1/sessions", json={"cwd": str(project_dir), "engine": "claude"}).json()
    return created["id"]


def test_session_lifecycle(client, state, session):
    url = "/api/sessions/" + session
    chat = state.mgr.conversations.get(session)
    assert client.patch(url, json={"title": "  New title  "}).json() == {"ok": True}
    assert chat.data["title"] == "New title"
    assert chat.data["titleAuto"] is False
    result = client.post(url + "/agent", json={"engine": "codex"}).json()
    assert result["sid"] == session and result["engine"] == "codex"
    assert client.post(url + "/limit-wait/resume").status_code == 409
    assert client.delete(url + "/limit-wait").json() == {"ok": True}
    assert client.delete(url).json() == {"ok": True}
    assert chat.data["deleted"] is True


def test_commands_and_timeouts(client, state, session, project_dir, monkeypatch):
    url = "/api/sessions/" + session
    mgr = state.mgr
    monkeypatch.setattr(mgr, "compact", AsyncMock())
    assert client.post(url + "/compact").json() == {"ok": True}
    mgr.compact.assert_awaited_once_with(session)
    mgr.compact.side_effect = ValueError("busy")
    assert client.post(url + "/compact").status_code == 400
    monkeypatch.setattr(mgr.limit_waits, "resume", AsyncMock())
    assert client.post(url + "/limit-wait/resume").json() == {"ok": True}
    assert mgr.limit_waits.resume.await_args.args[:2] == (session, "claude")
    caps = {"commands": ["help"]}
    monkeypatch.setattr(mgr, "capabilities", AsyncMock(return_value=caps))
    assert client.get(url + "/caps", params={"cwd": str(project_dir)}).json() == caps
    mgr.capabilities.assert_awaited_once_with(session, str(project_dir))
    mgr.capabilities.side_effect = TimeoutError()
    assert client.get(url + "/caps").status_code == 504


def test_agent_events_and_stop(client, state, monkeypatch):
    registry = state.mgr.agents
    registry.upsert("parent", "worker", source="delegation", name="Reviewer")
    registry.add_item("parent", "worker", {"id": "one", "type": "text", "text": "done"})
    url = "/api/sessions/parent/agents"
    assert client.get(url).json()["nodes"][0]["name"] == "Reviewer"
    result = client.get(url + "/worker/items").json()
    assert result["child"] == "parent"
    assert result["items"][0]["text"] == "done"
    assert client.get(url + "/unknown/items").status_code == 404
    monkeypatch.setattr(registry, "stop", AsyncMock())
    assert client.post(url + "/worker/stop").json() == {"ok": True}
    registry.stop.assert_awaited_once_with("parent", "worker")
    registry.stop.side_effect = ValueError("already stopped")
    assert client.post(url + "/worker/stop").status_code == 400


def test_legacy_codex_session(client, state, project_dir):
    repo = state.mgr.codex
    sid = "old-codex"
    repo.create(sid, str(project_dir))
    repo.path("damaged").write_bytes(b"{")
    assert repo.get("damaged") is None
    assert [row["id"] for row in repo.list()] == [sid]
    url = "/api/sessions/" + sid
    assert client.patch(url, json={"title": " a " * 90}).json() == {"ok": True}
    assert repo.get(sid)["title"] == (" a " * 90).strip()[:200]
    assert client.post(url + "/account", json={"engine": "claude", "id": "other"}).status_code == 400
    assert client.post(url + "/account", json={"engine": "codex", "id": "unknown"}).status_code == 400
    state.mgr.workers[sid] = object()
    assert client.delete(url).status_code == 409
    assert repo.exists(sid)
    del state.mgr.workers[sid]
    assert client.delete(url).json() == {"ok": True}
    assert not repo.exists(sid)


def test_native_session_access_checked_before_sdk_calls(client, state, project_dir, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from app.services import sessions

    info = Mock(return_value=SimpleNamespace(cwd=str(project_dir.parent)))
    monkeypatch.setattr(sessions.sessinfo, "get_session_info", info)
    rename = Mock()
    delete = Mock()
    monkeypatch.setattr(sessions.sdk, "rename_session", rename)
    monkeypatch.setattr(sessions.sdk, "delete_session", delete)
    url = "/api/sessions/native"
    assert client.patch(url, json={"title": "title"}).status_code == 404
    assert client.delete(url).status_code == 404
    rename.assert_not_called()
    delete.assert_not_called()
    info.return_value.cwd = str(project_dir)
    assert client.patch(url, json={"title": " title "}).json() == {"ok": True}
    rename.assert_called_once_with("native", "title", str(project_dir))
    state.mgr.workers["native"] = object()
    assert client.delete(url).status_code == 409
    delete.assert_not_called()
    del state.mgr.workers["native"]
    assert client.delete(url).json() == {"ok": True}
    delete.assert_called_once_with("native", str(project_dir))


def test_folder_patch_preserves_project_until_explicit_detach(client, session, project_dir):
    folder = project_dir / "sub"
    folder.mkdir()
    project = client.post("/api/projects", json={"folders": [str(folder)]}).json()
    url = f"/api/sessions/{session}/folder"
    assert client.patch(url, json={"projectId": "missing"}).status_code == 400
    result = client.patch(url, json={"projectId": project["id"]}).json()
    assert result["folder"] == str(folder)
    assert client.patch(url, json={"cwd": str(project_dir)}).status_code == 400
    assert client.patch(url, json={}).json()["projectId"] == project["id"]
    detached = client.patch(url, json={"projectId": None}).json()
    assert detached["projectId"] is None and detached["folder"] == str(folder)
    assert client.patch(url, json={"cwd": str(folder / "missing")}).status_code == 400
