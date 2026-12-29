from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.services import addons, argus


@pytest.fixture
def isolated_argus(monkeypatch, tmp_path):
    monkeypatch.setattr(argus, "_root", tmp_path)
    monkeypatch.setattr(argus, "_seen_app", None)
    monkeypatch.setattr(argus, "_cache", {})
    monkeypatch.setattr(argus, "_job", None)
    monkeypatch.setattr(addons, "on_change", Mock())
    monkeypatch.setattr(argus, "autostart", Mock())
    monkeypatch.setattr(argus, "launch", Mock())
    monkeypatch.setattr(argus, "_processes", lambda: [])
    monkeypatch.setattr(argus, "_version", lambda _: "1.0")
    monkeypatch.setattr(argus, "unsupported", lambda: None)
    path = tmp_path / "argus.exe"
    monkeypatch.setattr(argus, "find_app", lambda: {"path": path, "kind": "portable"})
    return path


def test_argus_unavailable(client, isolated_argus, monkeypatch):
    monkeypatch.setattr(argus, "unsupported", lambda: "unsupported")
    url = "/api/argus"
    assert client.get(url).json()["supported"] is False
    assert client.get(url + "/snapshot").json()["state"] == "unsupported"
    assert client.post(url + "/launch", json={}).status_code == 409
    assert client.post(url + "/install", json={"mode": "portable"}).status_code == 409
    assert client.put(url, json={"enabled": True}).status_code == 409
    argus.launch.assert_not_called()


def test_argus_contract(client, isolated_argus, monkeypatch):
    url = "/api/argus"
    monkeypatch.setattr(
        argus, "latest_release", lambda: {"version": "2.0", "url": "https://example.invalid", "other": 1}
    )
    assert client.get(url + "/release").json() == {"version": "2.0", "url": "https://example.invalid"}
    assert client.put(url, json={"enabled": True}).json()["enabled"]
    assert client.post(url + "/launch", json={"window": True}).status_code == 200
    argus.launch.assert_called_once_with(isolated_argus, hidden=False)
    monkeypatch.setattr(argus, "time", SimpleNamespace(monotonic=lambda: 10))
    ask = Mock(side_effect=[{"cpu": 15}, [{"name": "test"}]])
    monkeypatch.setattr(argus, "ask", ask)
    for _ in range(2):
        result = client.get(url + "/snapshot?sort=memory").json()
        assert result == {"state": "ok", "overview": {"cpu": 15}, "top": [{"name": "test"}]}
    assert ask.call_count == 2
    processes = Mock()
    processes.rows.return_value = [{"pid": 123}]
    monkeypatch.setattr(argus, "_process_access", lambda: processes)
    assert client.get(url + "/processes").json() == [{"pid": 123}]
    item = {"pid": 123, "name": "test", "started": "42", "confirmed": False}
    assert client.post(url + "/processes/stop", json=item).status_code == 400
    processes.stop.assert_not_called()
    assert client.post(url + "/processes/stop", json={**item, "confirmed": True}).json() == {"stopped": 123}
    processes.stop.assert_called_once_with(123, "test", "42")
    assert not argus._cache


def test_argus_installation_cannot_start_twice(client, isolated_argus, monkeypatch):
    # Replace the module reference so TestClient can still create its own threads.

    monkeypatch.setattr(argus, "_install", Mock())
    thread = Mock()
    monkeypatch.setattr(argus, "threading", SimpleNamespace(Thread=thread))
    url = "/api/v1/argus/install"
    job = client.post(url, json={"mode": "setup"}).json()["install"]
    assert job["mode"] == "setup" and job["stage"] == "prepare"
    assert client.post(url, json={"mode": "setup"}).status_code == 409
    thread.return_value.start.assert_called_once_with()
    assert thread.call_args.kwargs["target"] is argus._install
