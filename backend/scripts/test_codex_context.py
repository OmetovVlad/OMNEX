"""Regressions for active context vs cumulative Codex spend. No live model calls."""
import asyncio
import json
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.codex import CodexWorker, Store
from app.accounts import system_account
from app.codex_context import read_context


def token_count(total=119262, cached=117888, window=475000):
    return {"type": "event_msg", "payload": {"type": "token_count", "info": {
        "total_token_usage": {"input_tokens": 3717378, "total_tokens": 3738989},
        "last_token_usage": {"input_tokens": 119228, "cached_input_tokens": cached,
                             "output_tokens": 34, "reasoning_output_tokens": 0, "total_tokens": total},
        "model_context_window": window,
    }}}


class ContextTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.thread = str(uuid.uuid4())
        self.path = self.home / "sessions" / "2026" / "11" / "16" / f"rollout-test-{self.thread}.jsonl"
        self.path.parent.mkdir(parents=True)
        self.data = {"thread": self.thread, "context": 3717378}

    def write(self, *events):
        self.path.write_text("\n".join(json.dumps(event) for event in events) + "\n", "utf-8")

    def test_latest_request_is_context_not_accumulated_session_spend(self):
        self.write({"type": "turn_context", "payload": {"model": "gpt-6.1-sol"}}, token_count(),
                   {"type": "event_msg", "payload": {"type": "task_complete"}})
        state = read_context(self.home, self.data)
        self.assertEqual(state["context"], 119262)
        self.assertEqual(state["context_window"], 475000)
        self.assertEqual(state["context_usage"]["cached_input_tokens"], 117888)
        self.assertEqual(state["context_model"], "gpt-6.1-sol")

    def test_new_turn_model_does_not_relabel_previous_request(self):
        self.write({"type": "turn_context", "payload": {"model": "gpt-6.1-sol"}}, token_count(),
                   {"type": "turn_context", "payload": {"model": "gpt-6-astra"}})
        self.assertEqual(read_context(self.home, self.data)["context_model"], "gpt-6.1-sol")

    def test_large_tool_output_partial_line_and_empty_notification(self):
        self.write({"type": "turn_context", "payload": {"model": "gpt-6.1-terra"}},
                   token_count(), {"type": "response_item", "payload": {"text": "я" * 100000}},
                   {"type": "event_msg", "payload": {"type": "token_count", "info": None}})
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write('{"type":"event_msg","payload":')
        self.assertEqual(read_context(self.home, self.data)["context"], 119262)

    def test_compaction_invalidates_previous_request_and_cache(self):
        self.write(token_count(), {"type": "compacted", "payload": {}})
        state = read_context(self.home, self.data)
        self.assertIsNone(state["context"])
        self.assertIsNone(state["context_usage"])

    def test_estimated_post_compact_context_can_have_zero_billable_tokens(self):
        event = token_count(total=22747, cached=0)
        event["payload"]["info"]["last_token_usage"].update(input_tokens=0, output_tokens=0)
        self.write(token_count(), {"type": "compacted", "payload": {}}, event)
        state = read_context(self.home, self.data)
        self.assertEqual(state["context"], 22747)
        self.assertEqual(state["context_usage"]["input_tokens"], 0)

    def test_missing_rollout_discards_legacy_counter_but_preserves_new_measurement(self):
        self.assertIsNone(read_context(self.home, self.data)["context"])
        self.data.update(context_version=1, context=90000, context_window=258400)
        self.assertEqual(read_context(self.home, self.data)["context"], 90000)

    def test_missing_rollout_is_found_after_creation(self):
        self.assertIsNone(read_context(self.home, self.data)["context"])
        self.write(token_count())
        self.assertEqual(read_context(self.home, self.data)["context"], 119262)

    def test_store_reopening_repairs_legacy_context_without_changing_chat_history(self):
        self.write(token_count())
        with patch("app.codex.CODEX_HOME", self.home):
            store = Store(self.home / "app-data")
            data = store.create("chat", ".")
            data.update(self.data, items=[{"id": "old", "kind": "text", "text": "Keep this"}])
            store.save(data)
            restored = store.get("chat")
        self.assertEqual(restored["context"], 119262)
        self.assertEqual(restored["items"], data["items"])


class WorkerContextTests(unittest.IsolatedAsyncioTestCase):
    async def test_exec_completion_cannot_replace_context_with_millions_of_tokens(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory))
            data = store.create("test", directory)
            data.update(context_version=1, context=119262, context_window=475000)
            mgr = SimpleNamespace(cfg=SimpleNamespace(idle_timeout=.01),
                                  account_for=lambda *args: system_account("codex"), codex=store,
                                  publish=lambda *args: None, worker_done=lambda worker: None)
            worker = CodexWorker(mgr, "test", data)
            worker._handle({"type": "turn.completed", "usage": {"input_tokens": 3717378,
                            "cached_input_tokens": 3624448, "output_tokens": 21611}})
            self.assertEqual(worker.context, 119262)
            self.assertEqual(worker.state()["context_window"], 475000)
            await asyncio.wait_for(worker.task, 1)


if __name__ == "__main__":
    unittest.main()
