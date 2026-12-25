"""История чатов OMNEX для агентов: инструмент Chats/webapp_chats, MCP-мост и границы проекта."""
import asyncio
import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError

from app import api_tools, chat_history_mcp
from app.chat_history import ChatHistory
from app.codex import webapp_mcp_args
from app.config import Config
from app.providers import ApiWorker, system_prompt
from app.runner import Manager


class ChatHistoryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.projects_root, self.data = root / "Projects", root / "data"
        self.projects_root.mkdir()
        self.data.mkdir()
        self.folder = self.projects_root / "SimpleOne"
        self.other = self.projects_root / "Other"
        self.folder.mkdir()
        self.other.mkdir()
        self.cfg = SimpleNamespace(data_dir=self.data, project_roots=(str(self.projects_root),),
                                   model=None, permission_mode="default", port=8787)
        self.cfg.path_allowed = lambda path: Config.path_allowed(self.cfg, path)
        self.mgr = Manager(self.cfg)
        self.project = self.mgr.projects.create("SimpleOne", [str(self.folder)])
        self.history = self.mgr.chat_history

    def chat(self, sid, folder=None, project_id=None, updated=None, items=None):
        chat = self.mgr.conversations.create(sid, str(folder or self.folder), "claude", project_id=project_id)
        chat.items.extend(items or [])
        chat.data["updated"] = updated or 0
        chat.save()
        return chat

    @staticmethod
    def messages(*texts):
        return [{"kind": "user", "id": f"u{i}", "text": text, "images": 0} if i % 2 == 0 else
                {"kind": "text", "id": f"t{i}", "text": text, "engine": "api", "model": "vendor/m"}
                for i, text in enumerate(texts)]

    async def test_list_returns_only_chats_of_the_caller_project_and_period(self):
        self.chat("reader", project_id=self.project["id"], updated=1798166310000)
        self.chat("today", project_id=self.project["id"], updated=1798166458307, items=self.messages("Отчёт", "Готово"))
        self.chat("yesterday", project_id=self.project["id"], updated=1798088220634, items=self.messages("Старое", "Ответ"))
        self.chat("other", self.other, updated=1798166458307, items=self.messages("Чужой", "Ответ"))
        result = self.history.query("reader", {"action": "list", "since": "2026-12-25", "until": "2026-12-25"})
        self.assertEqual(result["project"], "SimpleOne")
        self.assertEqual(result["total"], 1)
        row = result["chats"][0]
        self.assertEqual((row["id"], row["title"], row["messages"]), ("today", "Новый чат", 2))
        self.assertIn("Готово", row["last_assistant"])
        self.assertNotIn("Старое", json.dumps(result, ensure_ascii=False))
        self.assertNotIn("Чужой", json.dumps(result, ensure_ascii=False))

    async def test_read_gives_dialogue_without_thinking_and_tools_and_supports_paging(self):
        items = [
            *self.messages("Вопрос 1", "Ответ 1", "Вопрос 2", "Ответ 2"),
            {"kind": "thinking", "id": "th", "text": "секретные размышления"},
            {"kind": "tool", "id": "tl", "name": "Bash", "input": {"command": "ls"}, "result": {"text": "шум"}},
        ]
        self.chat("reader", project_id=self.project["id"])
        self.chat("big", project_id=self.project["id"], updated=1798166458307, items=items)
        result = self.history.query("reader", {"action": "read", "chat_id": "big", "limit": 2})
        self.assertEqual(result["total_messages"], 4)
        self.assertEqual(result["first_index"], 2)  # по умолчанию — последние сообщения
        self.assertEqual([m["text"] for m in result["messages"]], ["Вопрос 2", "Ответ 2"])
        self.assertFalse(result["has_more"])
        earlier = self.history.query("reader", {"action": "read", "chat_id": "big", "offset": 0, "limit": 2})
        self.assertEqual([m["role"] for m in earlier["messages"]], ["user", "assistant"])
        self.assertEqual([m["text"] for m in earlier["messages"]], ["Вопрос 1", "Ответ 1"])
        self.assertTrue(earlier["has_more"])
        self.assertNotIn("секретные", json.dumps(result, ensure_ascii=False))
        self.assertNotIn("шум", json.dumps(result, ensure_ascii=False))

    async def test_cannot_read_own_chat_or_chat_of_another_project(self):
        self.chat("reader", project_id=self.project["id"])
        self.chat("other", self.other, items=self.messages("Чужой", "Ответ"))
        with self.assertRaises(ValueError):
            self.history.query("reader", {"action": "read", "chat_id": "reader"})
        with self.assertRaises(ValueError):
            self.history.query("reader", {"action": "read", "chat_id": "other"})

    async def test_query_by_substring_and_invalid_time(self):
        self.chat("reader", project_id=self.project["id"])
        self.chat("itsm", project_id=self.project["id"], updated=1798166458307,
                  items=self.messages("Про ITSM-1125", "Сделано"))
        self.assertEqual(self.history.query("reader", {"action": "list", "query": "1125"})["total"], 1)
        self.assertEqual(self.history.query("reader", {"action": "list", "query": "нет такого"})["total"], 0)
        with self.assertRaisesRegex(ValueError, "ISO 8601"):
            self.history.query("reader", {"action": "list", "since": "25.12.2026"})

    async def test_simple_chat_has_no_project_history(self):
        simple = self.mgr.conversations.workspace("plain")
        self.mgr.conversations.create("plain", simple, "claude")
        result = self.history.query("plain", {"action": "list"})
        self.assertIn("error", result)

    async def test_api_worker_runs_chats_tool_without_permission_prompt(self):
        self.chat("reader", project_id=self.project["id"])
        self.chat("today", project_id=self.project["id"], updated=1798166458307, items=self.messages("Отчёт", "Готово"))
        worker = ApiWorker.__new__(ApiWorker)
        worker.mgr = SimpleNamespace(prefs=SimpleNamespace(get=lambda sid: {"mode": "default"}),
                                     chat_history=self.history, publish=lambda *a: None, cfg=self.cfg)
        worker.sid, worker.items, worker.index, worker.seq = "reader", [], {}, 0
        worker.always, worker.cancel = set(), threading.Event()
        content, is_error = await worker._run_tool({"id": "call-1", "name": "Chats", "input": {"action": "list"}}, str(self.folder))
        result = json.loads(content)
        self.assertFalse(is_error)
        self.assertEqual([c["id"] for c in result["chats"]], ["today"])
        self.assertEqual(worker.items[0]["name"], "Chats")
        self.assertFalse(worker.items[0]["result"]["is_error"])

    def test_credentials_and_cli_wiring(self):
        token = self.history.token("s1")
        self.assertTrue(self.history.authorized("s1", f"Bearer {token}"))
        self.assertFalse(self.history.authorized("s2", f"Bearer {token}"))
        self.assertFalse(self.history.authorized("s1", ""))
        args = webapp_mcp_args(SimpleNamespace(chat_history=self.history), "sid-1")
        self.assertIn('mcp_servers.webapp_chats.tools.chats.approval_mode="approve"', args)
        env = next(a for a in args if a.startswith("mcp_servers.webapp_chats.env="))
        self.assertIn('"WEBAPP_CHATS_SID" = "sid-1"', env)
        prompts = system_prompt(str(self.folder), api_tools.definitions())
        self.assertIn("местное время ПК", prompts)
        self.assertIn("Chats", prompts)
        self.assertIn("инструментом Chats", prompts)
        names = [tool["name"] for tool in api_tools.definitions()]
        self.assertIn("Chats", names)
        self.assertIn("Chats", api_tools.READ_TOOLS)


class BridgeTests(unittest.TestCase):
    def test_lists_tool_and_forwards_request(self):
        init = chat_history_mcp.handle({"method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
        self.assertEqual(init["protocolVersion"], "2025-06-18")
        self.assertIn("диалоги", init["instructions"])
        tools = chat_history_mcp.handle({"method": "tools/list"})["tools"]
        self.assertEqual([t["name"] for t in tools], ["chats"])
        self.assertIs(tools[0]["_meta"]["anthropic/alwaysLoad"], True)

        sent = {"total": 1, "chats": [{"id": "c1"}]}
        with patch.dict("os.environ", {"WEBAPP_CHATS_SID": "s1", "WEBAPP_CHATS_URL": "http://127.0.0.1:1/api/chats/agent",
                                       "WEBAPP_CHATS_TOKEN": "t"}):
            with patch.object(chat_history_mcp, "urlopen", return_value=io.BytesIO(json.dumps(sent).encode())) as urlopen:
                reply = chat_history_mcp.handle({"method": "tools/call", "params": {
                    "name": "chats", "arguments": {"action": "list", "since": "2026-12-25"}}})
        request = urlopen.call_args.args[0]
        self.assertEqual(json.loads(request.data), {"sid": "s1", "action": "list", "since": "2026-12-25"})
        self.assertEqual(request.get_header("Authorization"), "Bearer t")
        self.assertFalse(reply["isError"])
        self.assertEqual(json.loads(reply["content"][0]["text"]), sent)

        error = HTTPError("u", 400, "Bad", {}, io.BytesIO(json.dumps({"detail": "Нет доступа"}).encode()))
        with patch.dict("os.environ", {"WEBAPP_CHATS_SID": "s1", "WEBAPP_CHATS_URL": "http://127.0.0.1:1/api/chats/agent",
                                       "WEBAPP_CHATS_TOKEN": "t"}):
            with patch.object(chat_history_mcp, "urlopen", side_effect=error):
                reply = chat_history_mcp.handle({"method": "tools/call", "params": {"name": "chats", "arguments": {}}})
        self.assertTrue(reply["isError"])
        self.assertIn("Нет доступа", reply["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()
