import json
from unittest.mock import Mock

import pytest

from app.core.exceptions import StorageFailure
from app.repositories.mcp import McpRepository
from app.repositories.project_links import ProjectLinks
from app.repositories.projects import ProjectRepository


def test_restore_legacy_projects_skips_broken_rows_and_deduplicates(tmp_path):
    path = tmp_path / "projects.json"
    first, second = str(tmp_path / "one"), str(tmp_path / "two")
    rows = [
        None,
        {"folders": []},
        {"folders": [first], "name": "missing id"},
        {"id": "p", "name": "Project", "folders": [None, first, first, {"path": second, "primary": True}]},
    ]
    path.write_text(json.dumps(rows), encoding="utf-8")
    repo = ProjectRepository(path)
    (project,) = repo.list_projects()
    assert [(folder.path, folder.primary) for folder in project.folders] == [(first, False), (second, True)]
    assert json.loads(path.read_text("utf-8")) == rows


def test_unknown_project_schema_blocks_overwrite(tmp_path):
    path = tmp_path / "projects.json"
    original = b'{"version":2,"projects":{}}'
    path.write_bytes(original)
    repo = ProjectRepository(path)
    assert repo.list_projects() == ()
    with pytest.raises(StorageFailure), repo.edit():
        pytest.fail("unknown data would be overwritten")
    assert path.read_bytes() == original


@pytest.mark.parametrize("engine", ["api", "codex"])
def test_worker_histories_do_not_lock_project_folder(tmp_path, engine):
    cwd = str(tmp_path / "project")
    data = {"id": "session", "cwd": cwd, "projectId": "p", "title": "keep"}
    rows = [data] if engine == "codex" else []
    workers = {"session"}
    links = ProjectLinks(tmp_path, lambda: rows, workers.__contains__)
    folder = links.codex if engine == "codex" else links.api
    folder.mkdir()
    path = folder / "session.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert not links.folder_in_use(cwd)
    workers.clear()
    assert links.folder_in_use(cwd)
    links.detach("other")
    assert json.loads(path.read_text("utf-8")) == data
    links.detach("p")
    assert json.loads(path.read_text("utf-8")) == {**data, "projectId": None}


@pytest.mark.parametrize("raw", [b"\xff", b'mcp_servers = "invalid"'])
def test_unreadable_mcp_configuration_is_preserved(tmp_path, raw):
    repo = McpRepository(tmp_path, Mock())
    repo.path.write_bytes(raw)
    if raw == b"\xff":
        with pytest.raises(StorageFailure):
            repo.servers()
    with pytest.raises(StorageFailure), repo.edit():
        pytest.fail("bad configuration would be overwritten")
    assert repo.path.read_bytes() == raw
