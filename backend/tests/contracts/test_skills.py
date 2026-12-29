from pathlib import Path

import pytest

from app import agent_defs


@pytest.mark.parametrize("route,field", [("skills", "body"), ("agent-defs", "prompt")])
@pytest.mark.parametrize("engine", ["claude", "codex"])
def test_project_definitions(client, project_dir, engine, route, field):
    cwd = project_dir / "app"
    cwd.mkdir()
    url = "/api/v1/" + route
    params = {"cwd": str(cwd), "engine": engine}
    body = {
        **params,
        "name": "reviewer",
        "scope": "project",
        "description": "Run a review",
        field: "Check tests",
    }
    assert client.post(url, json={**body, "cwd": str(cwd / "missing")}).status_code == 400
    saved = client.post(url, json=body)
    assert saved.status_code == 200, saved.text
    path = Path(saved.json()["path"])
    assert path.is_relative_to(cwd) and "Check tests" in path.read_text("utf-8")
    rows = client.get(url, params=params).json()
    assert any(row["name"] == "reviewer" and row["scope"] == "project" for row in rows)
    assert client.get(url + "/all", params={"engine": engine}).json()["projects"]
    item = url + "/project/reviewer"
    assert client.delete(item, params=params).json() == {"ok": True}
    assert not path.exists()
    assert client.delete(item, params=params).status_code == 404


def test_codex_settings(client, tmp_path, monkeypatch):
    monkeypatch.setattr(agent_defs, "CODEX_HOME", tmp_path)
    monkeypatch.setattr(agent_defs, "sync_config", lambda: None)
    config = tmp_path / "config.toml"
    config.write_text('model = "test"\n', encoding="utf-8")
    url = "/api/agent-defs/codex-settings"
    settings = {"enabled": False, "max_threads": 3, "max_depth": 2}
    assert client.post(url, json=settings).status_code == 200
    current = client.get(url).json()
    assert {key: current[key] for key in settings} == settings
    assert 'model = "test"' in config.read_text("utf-8")
