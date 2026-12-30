"""Offline regressions: reconnect with queued turns, validation, Codex overrides."""
import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import claude_agent_sdk as sdk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.runner import Worker, Manager, Prefs
from app.codex import CodexWorker, Store as CodexStore
from app.accounts import system_account


class SettingsTests(unittest.IsolatedAsyncioTestCase):
    async def test_reconnect_preserves_queued_turn(self):
        connections, seen = [], []
        started, release, finished = asyncio.Event(), asyncio.Event(), asyncio.Event()
        prefs = {"model": "sonnet", "effort": "low", "mode": "default"}

        class Client:
            def __init__(self, options):
                self.options = options
                self.out = asyncio.Queue()
                connections.append(options)
            async def __aenter__(self): return self
            async def __aexit__(self, *args): pass
            async def query(self, text):
                seen.append((text, self.options.model, self.options.effort))
                w.new = False
                if text == "first":
                    started.set()
                    await release.wait()
                else:
                    finished.set()
                self.out.put_nowait(sdk.ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1,
                                                      is_error=False, num_turns=1, session_id="test"))
            async def receive_messages(self):
                while True:
                    yield await self.out.get()

        with tempfile.TemporaryDirectory() as directory:
            mgr = SimpleNamespace(
                cfg=SimpleNamespace(cli_path=None, idle_timeout=.05, data_dir=Path(directory)),
                prefs=SimpleNamespace(get=lambda sid: dict(prefs)),
                account_for=lambda *args: system_account("claude"), accounts=SimpleNamespace(prepare=lambda _: None),
                publish=lambda *args: None, publish_all=lambda *args: None, worker_done=lambda w: None, hooks=None)
            with patch("app.runner.sdk.ClaudeSDKClient", Client), patch("app.runtime.claude.cli_binary", return_value="claude"):
                w = Worker(mgr, "test", directory, new=True, base=[])
                w.send("first", [])
                await asyncio.wait_for(started.wait(), 1)
                prefs.update(model="opus", effort="high")
                await w.apply_prefs("opus", None, effort_changed=True)
                w.send("second", [])
                release.set()
                await asyncio.wait_for(finished.wait(), 1)
                await asyncio.wait_for(w.task, 1)
        self.assertEqual(seen, [("first", "sonnet", "low"), ("second", "opus", "high")])
        self.assertEqual(connections[1].resume, "test")
        self.assertEqual(len(connections), 2)

    async def test_validation_and_incompatible_effort_reset(self):
        with tempfile.TemporaryDirectory() as directory:
            cfg = SimpleNamespace(data_dir=Path(directory), model=None, permission_mode="default")
            catalog = [{"value": "opus", "supportedEffortLevels": ["high", "max"]},
                       {"value": "haiku", "supportedEffortLevels": []}]
            (cfg.data_dir / "models.json").write_text(json.dumps(catalog))
            m = Manager.__new__(Manager)
            m.cfg, m.prefs, m.codex = cfg, Prefs(cfg), CodexStore(cfg.data_dir)
            m.api = SimpleNamespace(exists=lambda sid: False)
            m.workers = {}
            m.publish = lambda *args: None
            await m.set_prefs("test", "opus", None, "max")
            self.assertEqual(m.prefs.defaults["claude"], {"model": "opus", "effort": "max"})
            with self.assertRaises(ValueError):
                await m.set_prefs("test", "haiku", None, "high")
            self.assertEqual(m.prefs.defaults["claude"]["model"], "opus")
            self.assertEqual(m.prefs.get("test")["model"], "opus")
            result = await m.set_prefs("test", "haiku", None)
            self.assertIsNone(result["effort"])
            self.assertEqual(m.prefs.defaults["claude"], {"model": "haiku", "effort": "default"})
            with self.assertRaises(ValueError):
                await m.set_prefs("test", "codex-model", None)
            with self.assertRaises(ValueError):
                await m.set_prefs("test", None, None, "ultra")

    async def test_agent_defaults_persist_and_do_not_change_existing_sessions(self):
        with tempfile.TemporaryDirectory() as directory:
            cfg = SimpleNamespace(data_dir=Path(directory), model="sonnet", permission_mode="plan")
            prefs = Prefs(cfg)
            prefs.initialize("old", "claude")
            prefs.set("selected-claude", model="opus", effort="max")
            prefs.remember("selected-claude", "claude")
            prefs.set("selected-codex", model="codex-model", effort="ultra")
            prefs.remember("selected-codex", "codex")
            restored = Prefs(cfg)
            restored.initialize("new-claude", "claude")
            restored.initialize("new-codex", "codex")
            self.assertEqual(restored.get("new-claude"), {"model": "opus", "effort": "max", "mode": "plan"})
            self.assertEqual(restored.get("new-codex"), {"model": "codex-model", "effort": "ultra", "mode": "acceptEdits"})
            self.assertEqual(restored.get("old")["model"], "sonnet")
            restored.set("selected-codex", model="default", effort="default")
            restored.remember("selected-codex", "codex")
            restored.initialize("reset-codex", "codex")
            self.assertIsNone(restored.get("reset-codex")["model"])
            self.assertIsNone(restored.get("reset-codex")["effort"])
            self.assertEqual(restored.get("new-codex")["model"], "codex-model")

    async def test_codex_resume_receives_model_and_effort(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            (home / "config.toml").write_text('model="configured-model"\nmodel_reasoning_effort="medium"\n')
            prefs = {"model": "chosen-model", "effort": "high", "mode": "plan"}
            w = CodexWorker.__new__(CodexWorker)
            w.sid, w.cwd, w.data = "test", directory, {"thread": "thread-id"}
            w.mgr = SimpleNamespace(prefs=SimpleNamespace(get=lambda sid: prefs))
            with patch("app.codex.CODEX_HOME", home), patch("app.codex._codex_cmd", return_value=["codex"]):
                args = w._args([])
                self.assertIn("chosen-model", args)
                self.assertIn('model_reasoning_effort="high"', args)
                self.assertEqual(args[-3:], ["resume", "thread-id", "-"])
                prefs.update(model=None, effort=None)
                args = w._args([])
                self.assertIn("configured-model", args)
                self.assertIn('model_reasoning_effort="medium"', args)


if __name__ == "__main__":
    unittest.main()
