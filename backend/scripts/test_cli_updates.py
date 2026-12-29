"""Без обращений к реестрам и изменений реальных установок CLI."""
import asyncio
import os
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from app.services import cli_updates as cli
from app.runner import Manager
from app.services.updater import UpdateError, Updater


class VersionTests(unittest.TestCase):
    def test_numeric_comparison_and_cli_output(self):
        for engine, output, latest, available in (
            ("claude", "2.1.99 (Claude Code)", "2.1.100", True),
            ("codex", "codex-cli 0.100.0", "0.99.0", False),
            ("codex", "codex-cli 0.101.0-alpha.2", "0.101.0", True),
            ("codex", "codex-cli 0.100.0", "0.100.0", False),
        ):
            with self.subTest(output=output), patch.object(cli, "cli_run", return_value=SimpleNamespace(
                    returncode=0, stdout=output)), patch.object(cli, "latest_version", return_value=latest):
                status = cli.check_cli(engine, None)
                self.assertIsNone(status["error"])
                self.assertEqual(status["available"], available)

    def test_missing_cli_and_bad_explicit_path_do_not_contact_registry(self):
        with patch.object(cli, "cli_run", side_effect=ValueError), patch.object(cli, "latest_version") as fetch:
            self.assertEqual(cli.check_cli("codex", None),
                             dict(current=None, latest=None, available=False, error=None))
            self.assertIn("CLAUDE_CLI_PATH", cli.check_cli("claude", "missing")["error"])
            fetch.assert_not_called()

    def test_official_tags_and_claude_channel(self):
        with patch.object(cli, "read_json", return_value={"autoUpdatesChannel": "stable"}), \
                patch.object(cli.urllib.request, "urlopen", side_effect=[
                    BytesIO(b"2.3.4\n"), BytesIO(b'{"latest":"0.123.4","alpha":"0.124.0-alpha.1"}'),
                    BytesIO(b'{"latest":"0.123.4 --other"}')]) as fetch:
            self.assertEqual(cli.latest_version("claude"), "2.3.4")
            self.assertEqual(fetch.call_args.args[0].full_url, cli.CLAUDE_RELEASES + "/stable")
            self.assertEqual(cli.latest_version("codex"), "0.123.4")
            self.assertEqual(fetch.call_args.args[0].full_url, cli.CODEX_TAGS)
            with self.assertRaises(ValueError):
                cli.latest_version("codex")

    def test_exact_global_installation_and_version(self):
        prefix = Path("my installation").resolve()
        modules = prefix if os.name == "nt" else prefix / "lib"
        binary = modules / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"
        with patch.object(cli, "cli_binary", return_value=str(binary)), patch.object(cli.shutil, "which", return_value="npm"):
            cmd = cli.update_command("codex", None, "1.0.1")
            self.assertEqual(cmd[:6], ["npm", "install", "-g", "--prefix", str(prefix), "@openai/codex@1.0.1"])
        with patch.object(cli, "cli_binary", return_value="custom-claude") as resolve:
            self.assertEqual(cli.update_command("claude", "custom-claude", "1.0.1"), ["custom-claude", "update"])
            resolve.assert_called_once_with("claude", "custom-claude")

    def test_install_checks_actual_result_and_never_downgrades(self):
        with patch.object(cli, "installed_version", side_effect=["2.1.3", "2.1.1", "2.1.1"]), \
                patch.object(cli, "cli_binary", return_value="claude"), \
                patch.object(cli, "run_cli_command", return_value=SimpleNamespace(returncode=0)) as run:
            self.assertEqual(cli.install_cli("claude", None, "2.1.2"), "2.1.3")
            with self.assertRaises(UpdateError):
                cli.install_cli("codex", None, "1.0.1 other")
            run.assert_not_called()
            with self.assertRaisesRegex(UpdateError, "2.1.1"):
                cli.install_cli("claude", None, "2.1.2")
            run.assert_called_once()


class CliUpdateTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.events = []
        self.mgr = mgr = Manager.__new__(Manager)
        mgr.cfg = SimpleNamespace(cli_path=None)
        mgr.accounts = SimpleNamespace(jobs={}, items={})
        mgr.delegation = SimpleNamespace(jobs={})
        mgr.workers, mgr.cli_paused = {}, {}
        mgr.publish_all = self.events.append
        mgr.running = Mock(return_value=set())
        mgr.agents = SimpleNamespace(active=Mock(return_value=False))
        mgr.engine_of = lambda sid: sid
        self.cli = cli.CliUpdates(mgr, AsyncMock(return_value=True))
        self.up = Updater(mgr.publish_all, mgr.running, Path(self.temp.name), cli=self.cli)
        self.cli.status["claude"] = dict(current="2.1.1", latest="2.1.2", available=True, error=None)

    async def test_auto_check_opt_out_and_independent_failures(self):
        self.up.enabled = False
        self.up._check_sync = Mock(side_effect=OSError("offline"))

        def latest(engine):
            if engine == "claude":
                raise OSError("offline")
            return "0.2.0"

        with patch.object(cli, "installed_version", return_value="0.1.0") as version, \
                patch.object(cli, "latest_version", side_effect=latest), patch.object(cli, "install_cli") as install:
            await self.up.check()
            version.assert_not_called()
            result = await self.up.check(force=True)
            self.assertTrue(result["error"])
            self.assertTrue(result["cli"]["claude"]["error"])
            self.assertTrue(result["cli"]["codex"]["available"])
            self.assertEqual([e["state"] for e in self.events], ["checking", "idle"])
            install.assert_not_called()

    async def test_block_busy_unavailable_and_concurrent_installs(self):
        with self.assertRaises(UpdateError):
            await self.up.apply("codex")
        self.mgr.running.return_value = {"chat"}
        with self.assertRaises(UpdateError):
            await self.up.apply("claude")
        self.mgr.running.return_value = set()
        with patch.object(cli, "install_cli", return_value="2.1.2") as install:
            await self.up.apply("claude")
            self.assertEqual(self.up.public()["target"], "claude")
            self.assertTrue(self.up.updating)
            with self.assertRaises(UpdateError):
                await self.up.apply()
            await self.up._task
            install.assert_called_once_with("claude", None, "2.1.2")
        self.cli.refresh_claude.assert_awaited_once()
        self.assertIn({"type": "models_changed"}, self.events)
        self.assertEqual(self.events[-1]["cli"]["claude"]["current"], "2.1.2")
        self.assertFalse(self.events[-1]["cli"]["claude"]["available"])
        self.assertFalse(self.up.updating)

    async def test_codex_refreshes_models_for_each_home(self):
        self.mgr.accounts.items["x"] = SimpleNamespace(id="x", engine="codex", kind="managed")
        self.cli.status["codex"] = dict(current="0.1.0", latest="0.2.0", available=True, error=None)
        with patch.object(cli, "install_cli", return_value="0.2.0"), \
                patch.object(cli, "cli_run", return_value=SimpleNamespace(returncode=0)) as refresh:
            await self.up.apply("codex")
            await self.up._task
        self.assertEqual({(c.args[0].id, *c.args[1:]) for c in refresh.call_args_list},
                         {("x_system", "debug", "models"), ("x", "debug", "models")})
        self.assertTrue(self.cli.status["claude"]["available"])
        self.assertFalse(self.cli.status["codex"]["available"])

    async def test_failed_install_keeps_retry_and_releases_gate(self):
        with patch.object(cli, "install_cli", side_effect=UpdateError("test")), self.assertLogs(cli.log, "ERROR"):
            await self.up.apply("claude")
            await self.up._task
        self.assertFalse(self.mgr.cli_paused)
        self.assertTrue(self.cli.status["claude"]["available"])
        self.assertEqual(self.cli.status["claude"]["error"], "test")
        self.cli.refresh_claude.assert_not_awaited()

    async def test_workers_wait_during_update_and_background_work_is_preserved(self):
        worker = SimpleNamespace(sid="codex", account=cli.system_account("codex"), busy=False,
                                 closing=False, queue=asyncio.Queue())
        self.mgr.workers[worker.sid] = worker
        self.mgr.agents.active.return_value = True
        with self.assertRaises(ValueError):
            async with self.mgr.pause_cli("codex"):
                self.fail("background agents still running")
        self.assertFalse(worker.closing)
        self.mgr.agents.active.return_value = False

        async def close():
            self.assertIsNone(await worker.queue.get())
            del self.mgr.workers[worker.sid]

        worker.task = asyncio.create_task(close())
        async with self.mgr.pause_cli("codex"):
            self.assertTrue(worker.task.done())
            waiting = asyncio.create_task(self.mgr._ready_worker("codex"))
            await asyncio.sleep(0)
            self.assertFalse(waiting.done())
            self.assertIsNone(await self.mgr._ready_worker("claude"))
        self.assertIsNone(await asyncio.wait_for(waiting, timeout=1))
