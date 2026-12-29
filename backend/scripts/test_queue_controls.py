"""Очередь сообщений воркеров: отмена сообщения и «Отправить сразу» без вызова моделей."""
import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import claude_agent_sdk as sdk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.runner import Worker
from app.codex import CodexWorker
from app.providers import ApiWorker
from app.accounts import system_account


def item_with(worker, text):
    return next(i for i in worker.items if i.get("text") == text)


async def until(cond, timeout=3):
    async def wait():
        while not cond():
            await asyncio.sleep(.01)
    await asyncio.wait_for(wait(), timeout)


class ClaudeWorkerQueueTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_and_send_now(self):
        seen, interrupts = [], []
        started, release = asyncio.Event(), asyncio.Event()

        class Client:
            def __init__(self, options):
                self.options = options
                self.out = asyncio.Queue()

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def query(self, text):
                seen.append(text)
                if text == "first":
                    started.set()
                    await release.wait()
                self.out.put_nowait(sdk.ResultMessage(
                    subtype="success", duration_ms=1, duration_api_ms=1,
                    is_error=False, num_turns=1, session_id="test"))

            async def receive_messages(self):
                while True:
                    yield await self.out.get()

            async def interrupt(self):
                interrupts.append(True)
                release.set()

        with tempfile.TemporaryDirectory() as directory:
            mgr = SimpleNamespace(
                cfg=SimpleNamespace(cli_path=None, idle_timeout=.05, data_dir=Path(directory)),
                prefs=SimpleNamespace(get=lambda sid: {"model": "sonnet", "effort": "low", "mode": "default"}),
                account_for=lambda *args: system_account("claude"),
                accounts=SimpleNamespace(prepare=lambda _: None),
                publish=lambda *args: None, publish_all=lambda *args: None,
                worker_done=lambda w: None, hooks=None)
            with patch("app.runner.sdk.ClaudeSDKClient", Client), patch("app.runtime.claude.cli_binary", return_value="claude"):
                w = Worker(mgr, "queue-claude", directory, new=True, base=[])
                w.send("first", [])
                await asyncio.wait_for(started.wait(), 2)
                w.send("drop", [])
                w.send("keep", [])
                drop = item_with(w, "drop")
                self.assertTrue(drop.get("queued"))
                self.assertTrue(w.cancel_queued(drop["id"]))
                self.assertTrue(drop["cancelled"])
                self.assertFalse(drop["queued"])
                self.assertFalse(w.cancel_queued(drop["id"]))
                w.send("jump", [])
                jump = item_with(w, "jump")
                self.assertTrue(jump.get("queued"))
                self.assertTrue(await w.send_queued_now(jump["id"]))
                await until(lambda: len(seen) >= 3 and not w.busy)
                self.assertEqual(interrupts, [True])
                self.assertEqual(seen, ["first", "jump", "keep"])
                self.assertFalse(jump.get("queued"))
                await asyncio.wait_for(w.task, 2)

    async def test_queue_waits_for_turn_started_by_cli(self):
        """Ход начал сам CLI (фоновая задача), а сообщения ждут его конца в held_job и в очереди."""
        seen, interrupts = [], []
        started, release = asyncio.Event(), asyncio.Event()

        class Client:
            def __init__(self, options):
                self.options = options
                self.out = asyncio.Queue()

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def query(self, text):
                seen.append(text)
                self.out.put_nowait(sdk.ResultMessage(
                    subtype="success", duration_ms=1, duration_api_ms=1,
                    is_error=False, num_turns=1, session_id="test"))

            async def receive_messages(self):
                while True:
                    yield await self.out.get()

            async def interrupt(self):
                interrupts.append(True)
                release.set()

        with tempfile.TemporaryDirectory() as directory:
            mgr = SimpleNamespace(
                cfg=SimpleNamespace(cli_path=None, idle_timeout=.5, data_dir=Path(directory)),
                prefs=SimpleNamespace(get=lambda sid: {"model": "sonnet", "effort": "low", "mode": "default"}),
                account_for=lambda *args: system_account("claude"),
                accounts=SimpleNamespace(prepare=lambda _: None),
                publish=lambda *args: None, publish_all=lambda *args: None,
                worker_done=lambda w: None, hooks=None)
            with patch("app.runner.sdk.ClaudeSDKClient", Client), patch("app.runtime.claude.cli_binary", return_value="claude"):
                w = Worker(mgr, "queue-cli-turn", directory, new=True, base=[])
                w.send("first", [])
                await until(lambda: not w.busy and "first" in seen)
                client = w.client
                # CLI сам начинает ход (например, завершилась фоновая задача)
                client.out.put_nowait(sdk.AssistantMessage(content=[sdk.TextBlock("фон")], model="fake"))
                await until(lambda: w.busy)
                w.send("waiting", [])
                await until(lambda: w.held_job is not None)
                w.send("other", [])
                waiting, other = item_with(w, "waiting"), item_with(w, "other")
                self.assertTrue(waiting.get("queued"))
                self.assertEqual(w.state()["queued"], 2)
                self.assertTrue(w.cancel_queued(waiting["id"]))
                self.assertTrue(waiting["cancelled"])
                self.assertIsNone(w.held_job)
                self.assertEqual(w.state()["queued"], 1)
                w.send("jump", [])
                jump = item_with(w, "jump")
                self.assertTrue(await w.send_queued_now(jump["id"]))
                self.assertEqual(interrupts, [True])
                release.set()
                client.out.put_nowait(sdk.ResultMessage(
                    subtype="success", duration_ms=1, duration_api_ms=1,
                    is_error=False, num_turns=1, session_id="test"))
                await until(lambda: not w.busy and "jump" in seen and "other" in seen)
                self.assertEqual(seen, ["first", "jump", "other"])
                self.assertNotIn("waiting", seen)
                await asyncio.wait_for(w.task, 2)


class CodexWorkerQueueTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_and_send_now(self):
        seen, killed = [], []
        started, release = asyncio.Event(), asyncio.Event()

        with tempfile.TemporaryDirectory() as directory:
            mgr = SimpleNamespace(
                cfg=SimpleNamespace(idle_timeout=.05, data_dir=Path(directory)),
                account_for=lambda *args: system_account("codex"),
                accounts=SimpleNamespace(prepare=lambda _: None),
                codex=SimpleNamespace(save=lambda data: None),
                codex_limits=SimpleNamespace(invalidate=lambda *args: None),
                prefs=SimpleNamespace(get=lambda sid: {"model": None, "effort": None, "mode": "default"}),
                publish=lambda *args: None, publish_all=lambda *args: None,
                worker_done=lambda w: None, browser=None)
            with patch("app.codex.kill_process", side_effect=lambda pid: (killed.append(pid), release.set())):
                w = CodexWorker(mgr, "queue-codex", {"cwd": directory, "items": []})
                w.proc = SimpleNamespace(pid=123, poll=lambda: None)

                async def turn(text, images):
                    seen.append(text)
                    if text == "first":
                        started.set()
                        await release.wait()

                w._turn = turn
                w.send("first", [])
                await asyncio.wait_for(started.wait(), 2)
                w.send("drop", [])
                w.send("keep", [])
                w.send("jump", [])
                drop = item_with(w, "drop")
                self.assertTrue(w.cancel_queued(drop["id"]))
                self.assertTrue(drop["cancelled"])
                self.assertFalse(drop["queued"])
                jump = item_with(w, "jump")
                self.assertTrue(await w.send_queued_now(jump["id"]))
                await until(lambda: len(seen) >= 3 and not w.busy)
                self.assertEqual(killed, [123])
                self.assertEqual(seen, ["first", "jump", "keep"])
                await asyncio.wait_for(w.task, 2)


class ApiWorkerQueueTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_and_send_now(self):
        seen = []
        started = asyncio.Event()

        with tempfile.TemporaryDirectory() as directory:
            def no_account(*args):
                raise ValueError("нет аккаунта")

            mgr = SimpleNamespace(
                cfg=SimpleNamespace(idle_timeout=.05, data_dir=Path(directory)),
                account_for=no_account,
                publish=lambda *args: None, publish_all=lambda *args: None,
                worker_done=lambda w: None, browser=None)
            w = ApiWorker(mgr, "queue-api", {"cwd": directory})

            async def turn(text, images, skill_mentions=None):
                seen.append(text)
                if text == "first":
                    started.set()
                    while not w.cancel.is_set():
                        await asyncio.sleep(.01)

            w._turn = turn
            w.send("first", [])
            await asyncio.wait_for(started.wait(), 2)
            w.send("drop", [])
            w.send("keep", [])
            w.send("jump", [])
            drop = item_with(w, "drop")
            self.assertTrue(w.cancel_queued(drop["id"]))
            self.assertTrue(drop["cancelled"])
            self.assertFalse(drop["queued"])
            jump = item_with(w, "jump")
            self.assertTrue(await w.send_queued_now(jump["id"]))
            await until(lambda: len(seen) >= 3 and not w.busy)
            self.assertEqual(seen, ["first", "jump", "keep"])
            await asyncio.wait_for(w.task, 2)


if __name__ == "__main__":
    unittest.main()
