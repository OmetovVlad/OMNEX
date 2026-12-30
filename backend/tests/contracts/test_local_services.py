import subprocess
from types import SimpleNamespace
from unittest.mock import Mock

from app.services import local_services as local


def test_stopping_container_rechecks_project_before_calling_docker(client, project_dir, monkeypatch):
    identifier = "a" * 12
    path = str(project_dir)
    row = {
        "ID": identifier,
        "Names": "db",
        "Labels": "com.docker.compose.project.working_dir=" + path,
        "Ports": "127.0.0.1:5432->5432/tcp",
    }
    docker = Mock(return_value={"state": "ok", "containers": [row]})
    monkeypatch.setattr(local, "_docker_ps", docker)
    monkeypatch.setattr(local, "_docker_cache", {})
    monkeypatch.setattr(local, "_processes", Mock(return_value=[]))
    monkeypatch.setattr(local, "_probe", Mock(return_value={}))
    run = Mock(return_value=SimpleNamespace(returncode=0))
    monkeypatch.setattr(local, "shutil", SimpleNamespace(which=lambda name: "docker"))
    monkeypatch.setattr(
        local,
        "subprocess",
        SimpleNamespace(run=run, DEVNULL=subprocess.DEVNULL, TimeoutExpired=subprocess.TimeoutExpired),
    )
    result = client.get("/api/services", params={"path": path}).json()
    assert result["containers"][0]["id"] == identifier
    url = "/api/services/stop"
    body = {"path": path, "container": identifier}
    assert client.post(url, json={"path": path}).status_code == 400
    assert client.post(url, json={**body, "container": "bad"}).status_code == 400
    docker.return_value["containers"] = []
    assert client.post(url, json=body).status_code == 404
    run.assert_not_called()
    docker.return_value["containers"] = [row]
    assert client.post(url, json=body).json() == {"stopped": [identifier]}
    assert run.call_args.args[0] == ["docker", "stop", identifier]
    run.return_value = SimpleNamespace(returncode=1, stderr=b"busy")
    assert client.post(url, json=body).status_code == 409
    run.side_effect = OSError("offline")
    assert client.post(url, json=body).status_code == 504


def test_process_tree_refuses_protected_children(client, project_dir, monkeypatch):
    pid = 123
    url = "/api/services/stop"
    body = {"path": str(project_dir), "pid": pid}
    rows = Mock(return_value=[])
    monkeypatch.setattr(local, "_processes", rows)
    monkeypatch.setattr(local, "_protected", lambda cfg: ({999}, str(cfg.data_dir)))
    process = Mock(pid=pid)
    process.name.return_value = "server"
    process.parents.return_value = []
    child = Mock(pid=999)
    process.children.return_value = [child]
    wait = Mock(return_value=([process], [child]))
    monkeypatch.setattr(local, "psutil", SimpleNamespace(Process=Mock(return_value=process), wait_procs=wait))
    assert client.post(url, json=body).status_code == 404
    rows.return_value = [{"pid": pid, "system": True, "role": "OMNEX"}]
    assert client.post(url, json=body).status_code == 403
    rows.return_value[0]["system"] = False
    assert client.post(url, json=body).status_code == 403
    process.terminate.assert_not_called()
    child.terminate.assert_not_called()
    child.pid = 456
    assert client.post(url, json=body).json() == {"stopped": [pid, 456]}
    process.terminate.assert_called_once()
    child.terminate.assert_called_once()
    process.kill.assert_not_called()
    child.kill.assert_called_once()
