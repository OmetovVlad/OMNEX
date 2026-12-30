import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import Mock

import pytest

from app.services import storage


@pytest.fixture
def history(tmp_path, monkeypatch):
    homes = {engine: tmp_path / engine for engine in ("claude", "codex")}
    monkeypatch.setattr(storage, "SYSTEM_DIR", homes)
    monkeypatch.setattr(storage, "RESERVE", 0)
    folder = homes["claude"] / "projects"
    folder.mkdir(parents=True)
    (folder / "history").write_bytes(b"old")
    paused = []

    @asynccontextmanager
    async def pause(engine):
        paused.append(engine)
        yield

    mgr = Mock(pause_cli=pause)
    service = storage.Storage(mgr, tmp_path)
    return service, folder, tmp_path / "target", paused


def move(service, target):
    async def run():
        job = await service.start(str(target) if target else None)
        await service.task
        return job

    return asyncio.run(run())


def test_round_trip_with_live_changes(history):
    service, folder, target, paused = history
    assert service.info()["items"][0]["size"] == 3
    job = move(service, target)
    assert job["state"] == "done" and job["leftovers"] == []
    assert job["total"] == job["done"] == 3
    assert paused == ["claude", "codex"]
    real = target / "claude/projects"
    assert folder.samefile(real)
    assert (real / "history").read_bytes() == b"old"
    assert service.root() == str(target)
    assert service._plan(str(target)) == []
    (folder / "new").write_bytes(b"new")
    assert move(service, None)["state"] == "done"
    assert service.root() is None
    assert not storage._is_link(folder) and not real.exists()
    assert (folder / "history").read_bytes() == b"old"
    assert (folder / "new").read_bytes() == b"new"
    assert service.mgr.publish_all.call_count == 2


def test_reject_unsafe_destinations(history, monkeypatch):
    service, folder, target, _ = history
    for invalid in ("relative", str(folder / "history"), str(folder / "nested")):
        with pytest.raises(storage.StorageError):
            service._plan(invalid)
    monkeypatch.setattr(storage, "RESERVE", 2**80)
    with pytest.raises(storage.StorageError, match="мало места"):
        service._plan(str(target))
    target.mkdir()
    storage._make_link(folder.parent / "file-history", target)
    with pytest.raises(storage.StorageError, match="вручную"):
        service._plan(None)


def test_second_move_cannot_overlap(history):
    service, folder, target, _ = history

    async def run():
        await service.start(str(target))
        with pytest.raises(storage.StorageError, match="уже идёт"):
            await service.start(None)
        await service.task

    asyncio.run(run())
    assert service.job["state"] == "done"


@pytest.mark.parametrize("failure", ["copy", "link", "rename"])
def test_failed_move_preserves_source(history, monkeypatch, failure):
    service, folder, target, _ = history
    with monkeypatch.context() as patch:
        if failure == "copy":
            patch.setattr(storage.shutil, "copy2", Mock(side_effect=OSError("disk full")))
        elif failure == "link":
            patch.setattr(storage, "_make_link", Mock(side_effect=OSError("denied")))
        else:
            patch.setattr(storage.os, "rename", Mock(side_effect=PermissionError()))
        job = move(service, target)
    assert job["state"] == "error" and job["error"]
    assert service.root() is None
    assert not storage._is_link(folder)
    assert (folder / "history").read_bytes() == b"old"
    assert move(service, target)["state"] == "done"


def test_failed_restore_reinstates_link(history, monkeypatch):
    service, folder, target, _ = history
    assert move(service, target)["state"] == "done"
    with monkeypatch.context() as patch:
        patch.setattr(storage.os, "rename", Mock(side_effect=OSError("locked")))
        assert move(service, None)["state"] == "error"
    assert folder.samefile(target / "claude/projects")
    assert service.root() == str(target)
    assert (folder / "history").read_bytes() == b"old"
    assert move(service, None)["state"] == "done"


def test_verification_failure_keeps_backup(history, monkeypatch):
    service, folder, target, _ = history
    monkeypatch.setattr(storage, "missing_in", lambda *_: ["history"])
    job = move(service, target)
    (backup,) = job["leftovers"]
    assert (Path(backup) / "history").read_bytes() == b"old"
    assert (folder / "history").read_bytes() == b"old"


def test_incremental_copy_and_verification(history):
    _, folder, target, _ = history
    target.mkdir()
    src = folder / "history"
    dst = target / "history"
    dst.write_bytes(b"newer")
    stamp = src.stat().st_mtime + 60
    os.utime(dst, (stamp, stamp))
    assert storage.copy_tree(folder, target) == []
    assert dst.read_bytes() == b"newer"
    dst.write_bytes(b"x")
    os.utime(dst, ns=(src.stat().st_mtime_ns,) * 2)
    assert storage.missing_in(folder, target) == ["history"]
    assert storage.copy_tree(folder, target) == []
    assert dst.read_bytes() == b"old"
    dst.unlink()
    assert storage.missing_in(folder, target) == ["history"]
