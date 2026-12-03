"""Offline protocol and worker regressions for manual Codex compaction."""
import asyncio
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.codex import CodexWorker, Store
from app.accounts import system_account
from app.codex_compact import compact_thread


def notification(method, **params):
    return {"method": method, "params": {"threadId": "thread", **params}}


class ProtocolTests(unittest.TestCase):
    def run_protocol(self, events):
        sent, processes = [], []

        class Input:
            def write(self, raw): sent.append(json.loads(raw))
            def flush(self): pass
            def close(self): pass

        process = SimpleNamespace(stdin=Input(), stdout=io.BytesIO(
            b"\n".join(json.dumps(m).encode() for m in [
                {"id": 1, "result": {}}, {"id": 2, "result": {}}, *events])),
            poll=lambda: 0, wait=lambda **kw: 0)
        with patch("app.codex_compact.subprocess.Popen", return_value=process):
            compact_thread(["codex"], "thread", ".", {"model": "chosen", "effort": "high", "mode": "plan"}, processes.append)
        self.assertEqual(processes, [process, None])
        return sent

    def test_waits_for_completion_even_when_notifications_precede_ack(self):
        sent = self.run_protocol([
            notification("turn/started", turn={"id": "compact"}),
            {"id": 3, "result": {}},
            {"method": "turn/completed", "params": {"threadId": "other", "turn": {"id": "compact", "status": "failed"}}},
            notification("turn/completed", turn={"id": "compact", "status": "completed"}),
        ])
        resume = next(m["params"] for m in sent if m.get("method") == "thread/resume")
        self.assertEqual(resume["model"], "chosen")
        self.assertEqual(resume["config"]["model_reasoning_effort"], "high")
        self.assertEqual(resume["sandbox"], "read-only")
        self.assertEqual(sent[-1]["method"], "thread/compact/start")

    def test_ack_without_completion_is_not_success(self):
        with self.assertRaisesRegex(RuntimeError, "подтверждения"):
            self.run_protocol([{"id": 3, "result": {}}])

    def test_failed_turn_is_not_success(self):
        with self.assertRaisesRegex(RuntimeError, "provider failed"):
            self.run_protocol([
                {"id": 3, "result": {}},
                notification("turn/started", turn={"id": "compact"}),
                notification("turn/completed", turn={"id": "compact", "status": "failed", "error": {"message": "provider failed"}}),
            ])

    def test_protocol_error_is_reported(self):
        with self.assertRaisesRegex(RuntimeError, "unsupported"):
            self.run_protocol([{"id": 3, "error": {"message": "unsupported"}}])


class WorkerTests(unittest.IsolatedAsyncioTestCase):
    async def run_worker(self, fail=False):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory))
            data = store.create("test", directory)
            data.update(thread="same-thread", context=90000,
                        items=[{"kind": "text", "id": "old", "text": "Previous answer"}])
            mgr = SimpleNamespace(
                cfg=SimpleNamespace(data_dir=Path(directory), idle_timeout=.02), codex=store,
                account_for=lambda *args: system_account("codex"), accounts=SimpleNamespace(prepare=lambda _: None),
                prefs=SimpleNamespace(get=lambda _: {"model": "chosen", "effort": "high", "mode": "plan"}),
                codex_limits=SimpleNamespace(invalidate=lambda _: None),
                publish=lambda *a: None, publish_all=lambda *a: None, worker_done=lambda w: None)
            # Тест не должен зависеть от установленного Codex CLI.
            with patch("app.codex.compact_thread", side_effect=RuntimeError("offline") if fail else None), \
                 patch("app.codex._codex_cmd", return_value=["codex"]):
                worker = CodexWorker(mgr, "test", data)
                worker.compact()
                with self.assertRaises(ValueError): worker.compact()
                await asyncio.wait_for(worker.task, 1)
            saved = store.get("test")
            self.assertEqual(saved["thread"], "same-thread")
            self.assertEqual(saved["items"][0]["text"], "Previous answer")
            self.assertFalse(worker.compacting)
            return saved

    async def test_compaction_preserves_history_and_invalidates_old_size(self):
        saved = await self.run_worker()
        self.assertIsNone(saved["context"])
        self.assertTrue(any("Контекст Codex сжат" in i.get("text", "") for i in saved["items"]))

    async def test_failure_preserves_previous_context(self):
        saved = await self.run_worker(fail=True)
        self.assertEqual(saved["context"], 90000)
        self.assertEqual(saved["items"][-1]["kind"], "error")


if __name__ == "__main__":
    unittest.main()
