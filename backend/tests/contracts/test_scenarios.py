from unittest.mock import Mock

import pytest

from app.scenarios import gitflow, linear


@pytest.fixture
def scenario(client, state, project_dir, monkeypatch):
    # Exercise run creation and transitions without dispatching workers or creating worktrees.
    monkeypatch.setattr(state.scenarios, "_schedule", Mock())
    monkeypatch.setattr(gitflow, "is_repo", lambda cwd: cwd == str(project_dir))
    url = "/api/v1/scenarios"
    assert client.post(url, json={}).status_code == 400
    created = client.post(url, json={"template": "generic-loop"}).json()
    item = url + "/" + created["id"]
    created["project"]["cwd"] = str(project_dir)
    created["name"] = "Review"
    assert client.put(item, json=created).json()["name"] == "Review"
    return item


def test_scenario_lifecycle(client, scenario):
    assert client.get(scenario).json()["name"] == "Review"
    # Manual scenarios have no trigger to enable.
    assert not client.post(scenario + "/enabled", json={"enabled": True}).json()["enabled"]
    assert not client.get("/api/scenarios").json()["scenarios"][0]["enabled"]
    assert client.post(scenario + "/start", json={}).status_code == 400
    started = client.post(scenario + "/start", json={"text": "Check tests"}).json()
    url = "/api/scenarios/runs/" + started["run"]
    run = client.get(url).json()
    assert run["title"] == "Check tests" and run["status"] == "queued"
    assert "snapshot" not in run and "pending" not in run
    assert client.get(url + "/diff").json()["files"] == []
    assert client.delete(url).status_code == 400
    assert client.post(url + "/action", json={"action": "unknown"}).status_code == 400
    assert client.post(url + "/action", json={"action": "cancel"}).json()["status"] == "cancelled"
    assert client.delete(url).json() == {"ok": True}
    assert client.delete(scenario).json() == {"ok": True}
    for path in (url, url + "/diff", scenario):
        assert client.get(path).status_code == 404


def test_diff_after_workspace_cleanup(client, state, scenario, monkeypatch):
    run_id = client.post(scenario + "/start", json={"text": "Review"}).json()["run"]
    run = state.scenarios.run(run_id)
    run.update(branch="work", base_sha="base")
    url = f"/api/scenarios/runs/{run_id}/diff"
    git = Mock(side_effect=["", "head\n", "2\t1\ttext\n-\t-\timage\n", "patch", gitflow.GitError("failed")])
    monkeypatch.setattr(gitflow, "git", git)
    assert client.get(url).json()["head"] is None
    diff = client.get(url).json()
    assert diff["head"] == "head" and diff["patch"] == "patch"
    assert diff["files"] == [
        {"path": "text", "added": 2, "removed": 1, "binary": False},
        {"path": "image", "added": 0, "removed": 0, "binary": True},
    ]
    assert client.get(url).status_code == 400


def test_linear_metadata(client, monkeypatch):
    url = "/api/scenarios/linear"
    monkeypatch.setattr(linear, "configured", lambda: False)
    assert client.get(url).json()["ok"] is False
    monkeypatch.setattr(linear, "configured", lambda: True)
    monkeypatch.setattr(linear, "viewer", lambda: {"name": "User", "displayName": "U"})
    monkeypatch.setattr(linear, "teams", lambda: [{"name": "Test", "key": "T", "private": "hidden"}])
    info = client.get(url).json()
    assert info["viewer"] == {"name": "U", "full_name": "User"}
    assert info["teams"] == [{"key": "T", "name": "Test"}]
    meta = {"states": [{"name": "Done", "type": "completed"}], "labels": ["test"]}
    monkeypatch.setattr(linear, "team_meta", Mock(return_value=meta))
    assert client.get(url + "/team?key=T").json() == meta
    linear.team_meta.assert_called_once_with("T")
    linear.team_meta.side_effect = linear.LinearError("offline")
    assert client.get(url + "/team?key=T").json() == {"states": [], "labels": [], "error": "offline"}


@pytest.mark.parametrize(
    "method,path,body",
    [
        ("put", "missing", {}),
        ("delete", "missing", None),
        ("post", "missing/enabled", {"enabled": True}),
        ("post", "missing/start", {}),
        ("post", "runs/missing/action", {"action": "cancel"}),
        ("delete", "runs/missing", None),
    ],
)
def test_missing_scenario_or_run(client, method, path, body):
    assert client.request(method, "/api/scenarios/" + path, json=body).status_code == 404
