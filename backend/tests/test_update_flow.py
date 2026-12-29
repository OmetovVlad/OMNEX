from io import BytesIO
from unittest.mock import AsyncMock, Mock

import pytest

from app.services import updater


@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.setenv("UPDATE_REMOTE", "https://github.com/example/demo.git")
    monkeypatch.setenv("UPDATE_BRANCH", "main")
    monkeypatch.setenv("UPDATE_CHECK", "true")
    # A test must never restart the process or update the working checkout.
    monkeypatch.setattr(updater, "restart_process", lambda: pytest.fail("unexpected restart"))
    return updater.Updater(Mock(), lambda: False, tmp_path)


@pytest.mark.asyncio
async def test_archive_check_cache_and_failed_refresh(service, monkeypatch):
    response = BytesIO(
        b'[{"sha":"abc12345","commit":{"message":"Title","author":{"name":"A"},"committer":{"date":"D"}}}]'
    )
    fetch = Mock(side_effect=[response, OSError("offline")])
    monkeypatch.setattr(updater.urllib.request, "urlopen", fetch)
    service.check_on_open()
    task = service._open_check
    service.check_on_open()
    assert service._open_check is task
    await task
    result = await service.check()
    assert result["available"] and result["latest"]["zip"]
    assert result["latest"]["commits"] == [{"sha": "abc1234", "title": "Title", "author": "A", "date": "D"}]
    fetch.assert_called_once()
    result = await service.check(force=True)
    assert not result["available"] and "offline" in result["error"]
    assert result["state"] == "idle"
    assert [call.args[0]["state"] for call in service.publish.call_args_list] == ["checking", "idle"] * 2


@pytest.mark.asyncio
async def test_cli_update_blocks_concurrent_work(service):
    with pytest.raises(updater.UpdateError):
        await service.apply("codex")
    service.cli = Mock(status={"codex": {"available": True}}, install=AsyncMock(), check=AsyncMock())
    await service.apply("codex")
    assert service.public()["target"] == "codex"
    with pytest.raises(updater.UpdateError):
        await service.apply()
    assert (await service.check(force=True))["state"] == "updating"
    service.cli.check.assert_not_called()
    await service._task
    service.cli.install.assert_awaited_once_with("codex")
    assert not service.updating and service.public()["target"] == "omnex"


@pytest.mark.asyncio
async def test_update_failure_then_retry(service, monkeypatch):
    monkeypatch.setattr(service, "_apply_sync", Mock(side_effect=[updater.UpdateError("dirty"), False]))
    await service.apply()
    await service._task
    assert service.state == "error" and service.error == "dirty"
    await service.apply()
    await service._task
    assert service.state == "idle" and service.error is None
    assert service.checked and not service.available()


def test_frontend_build_preserves_previous_files_until_ready(service, monkeypatch):
    frontend = service.frontend
    dist = frontend / "dist"
    dist.mkdir(parents=True)
    (dist / "index.html").write_bytes(b"old")
    monkeypatch.setattr(service, "_set_step", Mock())
    monkeypatch.setattr(updater.shutil, "which", lambda tool: "npm")
    run = Mock()
    monkeypatch.setattr(service, "_run_tool", run)
    with pytest.raises(updater.UpdateError, match="index.html"):
        service._build_frontend([])
    assert (dist / "index.html").read_bytes() == b"old"

    def build(command, cwd):
        if command[1] == "run":
            (cwd / "dist-next").mkdir()
            (cwd / "dist-next/index.html").write_bytes(b"new")

    run.side_effect = build
    service._build_frontend(["frontend/package.json"])
    assert (dist / "index.html").read_bytes() == b"new"
    assert not (frontend / "dist-old").exists()
