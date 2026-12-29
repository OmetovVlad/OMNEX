from unittest.mock import AsyncMock

import pytest


@pytest.mark.parametrize("engine", ["claude", "codex"])
def test_job_lifecycle(client, state, project_dir, monkeypatch, engine):
    params = {"engine": engine}
    body = {
        "name": "Test",
        "prompt": "Review",
        "cwd": str(project_dir),
        "schedule": {"kind": "daily", "time": "09:00"},
    }
    url = "/api/v1/jobs"
    assert client.post(url, params=params, json={**body, "prompt": " "}).status_code == 400
    job = client.post(url, params=params, json=body).json()["id"]
    item = url + "/" + job
    assert client.patch(item, params=params, json={"enabled": False, "name": "Paused"}).json() == {"ok": True}
    tasks = client.get(url, params=params).json()["tasks"]
    assert len(tasks) == 1
    assert tasks[0]["id"] == job and tasks[0]["name"] == "Paused"
    assert tasks[0]["prompt"] == "Review" and tasks[0]["next_run"] is None
    assert client.patch(item, params=params, json={"schedule": {"kind": "unknown"}}).status_code == 400
    scheduler = state.jobs[engine]
    with monkeypatch.context() as patch:
        patch.setattr(scheduler, "run", AsyncMock(return_value="session"))
        assert client.post(item + "/run", params=params).json() == {"sid": "session"}
        scheduler.run.assert_awaited_once_with(job)
        scheduler.run.side_effect = ValueError("busy")
        assert client.post(item + "/run", params=params).status_code == 400
    assert client.delete(item, params=params).json() == {"ok": True}
    assert client.get(url, params=params).json()["tasks"] == []
    assert client.post(item + "/run", params=params).status_code == 404
    assert client.patch(item, params=params, json=body).status_code == 404
    assert client.delete(item, params=params).status_code == 404
