from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

from app.bootstrap import build_container
from app.core.config import load_config
from app.main import create_app


def test_upload_download_and_bounds(client, tmp_path, monkeypatch):
    file = client.post("/api/v1/upload", params={"name": "a.txt"}, content=b"one").json()
    path = Path(file["path"])
    assert path.is_relative_to(tmp_path / "data" / "uploads")
    link = client.get("/api/download/link", params={"path": str(path)}).json()
    result = TestClient(client.app).get(link["url"])
    assert result.content == b"one"
    assert result.headers["content-security-policy"] == "default-src 'none'"
    outside = tmp_path / "data" / "uploads-old" / "private.txt"
    outside.parent.mkdir()
    outside.write_bytes(b"other")
    assert client.get("/api/download/link", params={"path": str(outside)}).status_code == 404
    assert client.post("/api/upload?name=x", content=b"").status_code == 400
    monkeypatch.setattr("app.services.files.MAX_UPLOAD", 1)
    assert client.post("/api/upload?name=x", content=b"too much").status_code == 413
    assert list(path.parent.iterdir()) == [path]


def test_preferences_per_app(client, tmp_path):
    assert client.patch("/api/ui-prefs", json={"values": {"theme": "dark"}}).json() == {"changed": ["theme"]}
    other = build_container(replace(load_config(), data_dir=tmp_path / "second"))
    second = TestClient(create_app(other), headers=dict(client.headers))
    assert second.get("/api/v1/ui-prefs").json() == {}
    assert client.get("/api/ui-prefs").json() == {"theme": "dark"}


def test_mkdir_and_git_errors(client, tmp_path):
    root = tmp_path / "projects"
    root.mkdir()
    body = {"path": str(root), "name": "new"}
    assert client.post("/api/fs/mkdir", json=body).status_code == 200
    assert client.post("/api/v1/fs/mkdir", json=body).status_code == 409
    assert client.get("/api/git/status", params={"path": str(root)}).status_code == 404
    assert client.get("/api/fs/list", params={"path": str(tmp_path / "data")}).status_code == 403


def test_long_unicode_upload(client):
    name = "я" * 140 + ".txt"
    upload = client.post("/api/v1/upload", params={"name": name}, content=b"one").json()
    path = Path(upload["path"])
    assert upload["name"] == name
    assert path.suffix == ".txt"
    assert path.read_bytes() == b"one"


def test_mcp_api_preserves_config_and_hides_credentials(client, tmp_path):
    from app.repositories.mcp import McpRepository
    from app.services.mcp import McpService

    client.app.state.container.mcp = McpService(McpRepository(tmp_path, lambda: None))
    payload = {"name": "demo", "transport": "stdio", "command": "example", "env": {"KEY": "private"}}
    assert client.post("/api/v1/codex/mcp", json=payload).status_code == 200
    assert client.post("/api/codex/mcp", json=payload).status_code == 409
    assert client.get("/api/codex/mcp").json() == [{"name": "demo", "transport": "stdio", "enabled": True}]
    assert client.delete("/api/v1/codex/mcp/demo").status_code == 200
    assert client.delete("/api/codex/mcp/demo").status_code == 404


def test_invalid_account_and_folder(client, tmp_path):
    assert client.get("/api/v1/accounts/unknown/login").status_code == 404
    assert client.get("/api/limits/codex?account=unknown").status_code == 400
    assert client.get("/api/v1/limits/claude/resets?account=unknown").status_code == 400
    body = {"name": "example", "scope": "project", "cwd": str(tmp_path), "body": "x", "description": "y"}
    assert client.post("/api/v1/skills", json=body).status_code == 400


def test_scenario_state_per_application(client, tmp_path):
    other = build_container(replace(load_config(), data_dir=tmp_path / "second"))
    second = TestClient(create_app(other), headers=dict(client.headers))
    other.scenarios.items.append({"id": "second"})
    assert client.get("/api/v1/scenarios").json()["scenarios"] == []
    assert second.get("/api/scenarios").json()["scenarios"][0]["id"] == "second"
    assert client.get("/api/v1/scenarios/runs/missing").status_code == 404


def test_project_orchestrator_round_trip(client, tmp_path):
    from app.repositories.projects import ProjectRepository

    root = tmp_path / "projects"
    root.mkdir()
    project = client.post("/api/projects", json={"folders": [str(root)]}).json()
    path = "/projects/" + project["id"] + "/orchestrator"
    assert project["orchestrator"] is None
    assert client.put("/api" + path, json={"orchestrator": {"on": "yes"}}).status_code == 400
    lead = {"on": True, "engine": "claude", "model": "sonnet", "account": None, "effort": "medium"}
    response = client.put("/api/v1" + path, json={"orchestrator": lead})
    assert response.json()["orchestrator"] == lead
    repository = ProjectRepository(tmp_path / "data" / "projects.json")
    assert repository.list_projects()[0].public() == response.json()
    assert client.get("/api/projects").json() == [response.json()]
    assert client.put("/api" + path, json={"orchestrator": None}).json()["orchestrator"] is None


def test_storage_move_and_conflict(client, state, tmp_path, monkeypatch):
    from unittest.mock import AsyncMock

    from app.services import storage

    monkeypatch.setattr(storage, "SYSTEM_DIR", {"claude": tmp_path / "a", "codex": tmp_path / "b"})
    result = client.get("/api/storage").json()
    assert result["root"] is None and result["items"] == []
    assert client.post("/api/storage/move", json={"root": "relative"}).status_code == 409
    start = AsyncMock(return_value={"state": "copying"})
    monkeypatch.setattr(state.storage, "start", start)
    assert client.post("/api/storage/move", json={}).json() == {"state": "copying"}
    start.assert_awaited_once_with(None)


def test_update_check_and_conflict(client, state, monkeypatch):
    from unittest.mock import AsyncMock

    from app.services.updater import UpdateError

    assert client.get("/api/update").json() == state.updater.public()
    check = AsyncMock(return_value={"available": True})
    apply = AsyncMock(side_effect=UpdateError("busy"))
    monkeypatch.setattr(state.updater, "check", check)
    monkeypatch.setattr(state.updater, "apply", apply)
    assert client.post("/api/update/check").json() == {"available": True}
    check.assert_awaited_once_with(force=True)
    assert client.post("/api/update/apply?target=codex").status_code == 409
    apply.assert_awaited_once_with("codex")
    apply.side_effect = None
    assert client.post("/api/update/apply").json() == state.updater.public()
    apply.assert_awaited_with("omnex")


def test_idle_browser_stop(client, state):
    assert client.get("/api/browser").json()["running"] is False
    assert client.post("/api/browser/stop").json() == {"ok": True}
    assert state.browser.stopped
