import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import auth
from app.bootstrap import build_container
from app.config import load_config
from app.core.exceptions import InvalidInput
from app.entities.project import Project
from app.main import create_app
from app.projects import Projects


@pytest.fixture
def config(tmp_path):
    return replace(load_config(), data_dir=tmp_path / "data", project_roots=(str(tmp_path),))


def test_app_factory_defers_runtime_start(config):
    app = create_app()
    assert not hasattr(app.state, "container")
    assert not config.data_dir.exists()


def test_versioned_and_original_routes_share_data_and_auth(config, tmp_path):
    state = build_container(config)
    client = TestClient(create_app(state))
    for url in ("/api/projects", "/api/v1/projects"):
        assert client.get(url).status_code == 401
        assert client.post(url, json={}).status_code == 401
    token = auth.make_token(config.secret_key, config.auth_user, 3600)
    client.headers["authorization"] = "Bearer " + token
    assert (
        client.post("/api/v1/projects", headers={"origin": "https://invalid.example"}, json={}).status_code
        == 403
    )
    response = client.post("/api/v1/projects", json={"folders": [str(tmp_path)]})
    assert response.status_code == 200
    project = response.json()
    assert client.get("/api/projects").json() == [project]
    assert set(project) == {
        "id",
        "name",
        "folders",
        "hidden",
        "hiddenAt",
        "orchestrator",
        "createdAt",
        "updatedAt",
    }
    assert client.patch("/api/v1/projects/missing", json={"name": "new"}).status_code == 400
    assert client.delete("/api/v1/projects/missing").status_code == 404
    assert client.post("/api/v1/projects", json={}).status_code == 400
    assert client.post("/api/v1/projects", json={"folders": "bad"}).status_code == 422
    session = state.mgr.api.create("a-test", str(tmp_path))
    session["projectId"] = project["id"]
    state.mgr.api.save(session)
    assert client.delete("/api/projects/" + project["id"]).status_code == 200
    assert state.mgr.api.get("a-test")["projectId"] is None
    assert client.get("/api/v1/projects").json() == []


def test_websocket_auth_handshake_and_ping(config):
    state = build_container(config)
    state.updater.check_on_open = Mock()
    client = TestClient(create_app(state))
    with client.websocket_connect("/api/ws") as ws:
        ws.send_json({"op": "auth", "token": auth.make_token(config.secret_key, config.auth_user, 3600)})
        hello = ws.receive_json()
        assert hello["type"] == "hello" and hello["projects"] == []
        ws.receive_json()
        ws.send_json({"op": "ping"})
        assert ws.receive_json() == {"type": "pong"}
    assert not state.mgr.events.connections


def test_lifespan_stops_tasks(config, monkeypatch):
    state = build_container(config)
    for service, method in (
        (state.mgr, "start_accounts"),
        (state.mgr, "resume_interrupted"),
        (state.updater, "loop"),
        (state.browser, "close"),
    ):
        monkeypatch.setattr(service, method, AsyncMock())
    monkeypatch.setattr("app.bootstrap.refresh_models", AsyncMock())
    monkeypatch.setattr("app.bootstrap.argus.autostart", Mock())
    monkeypatch.setattr(state.mgr.processes, "reap", Mock())
    with TestClient(create_app(state)) as client:
        assert client.get("/api/health").json()["ok"]
        assert client.get("/api/v1/health").json()["ok"]
    state.browser.close.assert_awaited_once()
    assert state.mgr.shutting_down


def test_project_failure_keeps_snapshot_and_file(config, tmp_path, monkeypatch):
    config.data_dir.mkdir()
    publish = Mock()
    service = Projects(config, publish).service
    project = service.create(None, [str(tmp_path)])
    publish.reset_mock()
    monkeypatch.setattr("app.infrastructure.json_storage.os.replace", Mock(side_effect=PermissionError))
    with pytest.raises(OSError, match="сохранить проекты"):
        service.rename(project.id, "new")
    assert service.get(project.id) == project
    assert Projects(config).public() == [project.public()]
    publish.assert_not_called()
    assert not list(config.data_dir.glob("*.tmp"))


def test_corrupt_file_is_not_overwritten(config, tmp_path):
    config.data_dir.mkdir()
    path = config.data_dir / "projects.json"
    path.write_text("{", encoding="utf-8")
    service = Projects(config).service
    assert not service.list_projects()
    with pytest.raises(OSError):
        service.create(None, [str(tmp_path)])
    assert path.read_text() == "{"


def test_concurrent_claim_has_one_winner(config, tmp_path):
    config.data_dir.mkdir()
    service = Projects(config).service

    def claim(i):
        try:
            return service.create(str(i), [str(tmp_path)])
        except InvalidInput:
            return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(bool(p) for p in pool.map(claim, range(8))) == 1
    assert len(json.loads(service.repository.path.read_text())["projects"]) == 1


def test_primary_is_required():
    with pytest.raises(ValidationError, match="основная папка"):
        Project.model_validate(
            {"id": "p", "name": "x", "folders": [{"path": "/test"}], "createdAt": 1, "updatedAt": 1}
        )


def test_config_precedence_and_no_secret_repr(tmp_path, monkeypatch):
    from app.core import config

    env = tmp_path / "settings"
    env.write_text("AUTH_USER=other\nPROFILE_TEST=ignore\nSECRET_KEY=from-file\n", encoding="utf-8")
    monkeypatch.setattr(config, "ENV_PATH", env)
    monkeypatch.setenv("AUTH_USER", "override")
    monkeypatch.setenv("SECRET_KEY", "sensitive-value")
    monkeypatch.delenv("PROFILE_TEST", raising=False)
    cfg = config.load_config()
    assert cfg.auth_user == "override"
    assert cfg.secret_key == b"sensitive-value"
    assert "sensitive-value" not in repr(cfg)
    assert "PROFILE_TEST" not in config.os.environ
