"""Реестр исполнителей и разбор событий Claude: субагенты, фоновые задачи, пробуждения."""

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import claude_agent_sdk as sdk

from app.agents import Registry
from app.claude_agents import ClaudeAgents


class FakeManager:
    def __init__(self, root):
        self.sent = []
        self.workers = {}
        self.conversations = SimpleNamespace(owners={}, get=lambda sid: None)
        self.agents = Registry(self, root)

    def engine_of(self, sid):
        return "claude"

    def _publish(self, sid, msg):
        self.sent.append(msg)


def task_started(task_id, tool_use_id, task_type="local_agent", description="d"):
    return sdk.TaskStartedMessage(subtype="task_started", data={}, task_id=task_id, description=description,
                                  uuid="u", session_id="s", tool_use_id=tool_use_id, task_type=task_type)


class RegistryTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.mgr = FakeManager(self.root)
        self.worker = SimpleNamespace(mgr=self.mgr, sid="s1", client=None)
        self.subs = ClaudeAgents(self.worker)
        self.reg = self.mgr.agents

    def nodes(self):
        return {n["id"]: n for n in self.reg.list("s1")}

    def test_sync_subagent_lifecycle(self):
        self.subs.tool_use(sdk.ToolUseBlock(id="tu1", name="Agent", input={
            "subagent_type": "Explore", "description": "Найти тесты", "prompt": "Найди все тесты"}))
        node = self.nodes()["tu1"]
        self.assertEqual((node["name"], node["status"], node["prompt"]), ("Explore", "running", "Найди все тесты"))
        self.subs.task(task_started("a123", "tu1"))
        self.assertEqual((self.nodes()["tu1"]["task_id"], self.nodes()["tu1"]["can_stop"]), ("a123", True))
        # живая лента: задача, текст, вызов, результат
        self.subs.sub_user(sdk.UserMessage(content="Найди все тесты", uuid="p1", parent_tool_use_id="tu1"))
        self.subs.sub_assistant(sdk.AssistantMessage(
            content=[sdk.TextBlock("Ищу"), sdk.ToolUseBlock("g1", "Grep", {"pattern": "def test"})],
            model="m", parent_tool_use_id="tu1", uuid="m1"))
        self.assertEqual(self.nodes()["tu1"]["zone"], "library")
        self.subs.sub_user(sdk.UserMessage(content=[sdk.ToolResultBlock("g1", "a.py:1", False)], parent_tool_use_id="tu1"))
        items = self.reg.items_of("s1", "tu1")
        self.assertEqual([i["kind"] for i in items], ["user", "text", "tool"])
        self.assertEqual(items[2]["result"]["text"], "a.py:1")
        progress = sdk.TaskProgressMessage(subtype="task_progress", data={}, task_id="a123", description="d",
                                           usage={"total_tokens": 500, "tool_uses": 1, "duration_ms": 900},
                                           uuid="u", session_id="s", last_tool_name="Bash")
        self.subs.task(progress)
        self.assertEqual((self.nodes()["tu1"]["zone"], self.nodes()["tu1"]["usage"]["total_tokens"]), ("terminal", 500))
        self.subs.tool_result("tu1", "Нашёл 3 теста", False, {"status": "completed", "agentId": "a123",
                                                             "totalTokens": 900, "totalToolUseCount": 2,
                                                             "totalDurationMs": 1500})
        node = self.nodes()["tu1"]
        self.assertEqual((node["status"], node["summary"], node["agent_id"], node["can_stop"]),
                         ("completed", "Нашёл 3 теста", "a123", False))
        self.assertEqual(node["usage"]["total_tokens"], 900)
        self.assertIn("agent_item", {m["type"] for m in self.mgr.sent})

    def test_background_agent_survives_turn(self):
        self.subs.tool_use(sdk.ToolUseBlock(id="tu2", name="Agent", input={"description": "Фон", "run_in_background": True}))
        self.subs.tool_result("tu2", "launched", False, {"status": "async_launched", "agentId": "b1"})
        self.subs.end_turn(interrupted=False)
        self.assertEqual(self.nodes()["tu2"]["status"], "running")
        self.subs.task(task_started("b1", "tu2"))
        note = sdk.TaskNotificationMessage(subtype="task_notification", data={}, task_id="b1", status="completed",
                                           output_file="", summary="Готово", uuid="u", session_id="s", tool_use_id="tu2")
        self.subs.task(note)
        self.assertEqual((self.nodes()["tu2"]["status"], self.nodes()["tu2"]["summary"]), ("completed", "Готово"))

    def resume_and_finish(self, node_id, task_id):
        """SendMessage: CLI снова присылает task_started с тем же task_id, но с id вызова SendMessage."""
        self.subs.task(task_started(task_id, "send1"))
        node = self.nodes()[node_id]
        self.assertEqual((node["status"], node["background"], node["ended"], node["summary"], node["can_stop"]),
                         ("running", True, None, None, True))
        self.assertNotIn("send1", self.nodes())
        self.subs.sub_assistant(sdk.AssistantMessage(content=[sdk.ToolUseBlock("b9", "Bash", {"command": "npm test"})],
                                                     model="m", parent_tool_use_id=node_id))
        self.assertEqual(self.nodes()[node_id]["zone"], "terminal")
        self.subs.end_turn(interrupted=False)
        self.assertEqual(self.nodes()[node_id]["status"], "running")
        self.assertEqual([n["id"] for n in self.subs.pending()], [node_id])  # CLI нельзя закрывать по простою
        self.subs.task(sdk.TaskNotificationMessage(
            subtype="task_notification", data={}, task_id=task_id, status="completed", output_file="",
            summary="Доделал", uuid="u", session_id="s", tool_use_id="send1"))
        node = self.nodes()[node_id]
        self.assertEqual((node["status"], node["summary"], node["action"]), ("completed", "Доделал", "Закончил"))
        self.assertGreaterEqual(node["ended"], node["started"])

    def test_finished_sync_agent_resumed_by_message(self):
        self.subs.tool_use(sdk.ToolUseBlock(id="tu5", name="Agent", input={"description": "Проверка"}))
        self.subs.task(task_started("c1", "tu5"))
        self.subs.tool_result("tu5", "Первый итог", False, {"status": "completed", "agentId": "c1"})
        self.assertEqual(self.nodes()["tu5"]["status"], "completed")
        self.resume_and_finish("tu5", "c1")

    def test_agent_resumed_after_server_restart(self):
        self.subs.tool_use(sdk.ToolUseBlock(id="tu6", name="Agent", input={"description": "Долгий", "run_in_background": True}))
        self.subs.task(task_started("d1", "tu6"))
        self.reg.flush()
        self.mgr.agents = self.reg = Registry(self.mgr, self.root)
        self.assertEqual((self.nodes()["tu6"]["status"], self.nodes()["tu6"]["action"]), ("stopped", "Прерван перезапуском"))
        self.resume_and_finish("tu6", "d1")

    def test_late_start_does_not_revive_finished_shell(self):
        self.subs.task(task_started("bash2", "tb2", task_type="local_bash", description="ls"))
        self.subs.task(sdk.TaskUpdatedMessage(subtype="task_updated", data={}, task_id="bash2", patch={"status": "completed"}))
        self.subs.task(task_started("bash2", "tb2", task_type="local_bash", description="ls"))
        self.assertEqual(self.nodes()["tb2"]["status"], "completed")

    def test_interrupted_turn_stops_sync_agents(self):
        self.subs.tool_use(sdk.ToolUseBlock(id="tu3", name="Task", input={"description": "x"}))
        self.subs.end_turn(interrupted=True)
        self.assertEqual(self.nodes()["tu3"]["status"], "stopped")

    def test_background_shell_and_stop(self):
        self.subs.task(task_started("bash1", "tb", task_type="local_bash", description="npm run dev"))
        node = self.nodes()["tb"]
        self.assertEqual((node["kind"], node["can_stop"], node["background"]), ("shell", True, True))
        stopped = []

        async def stop_task(task_id):
            stopped.append(task_id)
        self.worker.client = SimpleNamespace(stop_task=stop_task)
        asyncio.run(self.subs.stop(self.reg.get("s1", "tb")))
        self.assertEqual(stopped, ["bash1"])
        upd = sdk.TaskUpdatedMessage(subtype="task_updated", data={}, task_id="bash1", patch={"status": "killed"})
        self.subs.task(upd)
        self.assertEqual(self.nodes()["tb"]["status"], "stopped")

    def test_nested_subagent(self):
        self.subs.tool_use(sdk.ToolUseBlock(id="outer", name="Agent", input={"description": "outer"}))
        self.subs.sub_assistant(sdk.AssistantMessage(content=[sdk.ToolUseBlock("inner", "Agent", {"subagent_type": "Plan"})],
                                                     model="m", parent_tool_use_id="outer"))
        inner = self.nodes()["inner"]
        self.assertEqual((inner["parent"], inner["depth"], inner["name"]), ("outer", 2, "Plan"))
        self.subs.sub_user(sdk.UserMessage(content=[sdk.ToolResultBlock("inner", "план", False)], parent_tool_use_id="outer"))
        self.assertEqual(self.nodes()["inner"]["status"], "completed")

    def test_wakeup_and_close(self):
        self.subs.tool_use(sdk.ToolUseBlock(id="w1", name="ScheduleWakeup", input={"delaySeconds": 600, "reason": "ждём CI"}))
        node = self.nodes()["w1"]
        self.assertEqual((node["kind"], node["status"]), ("cron", "scheduled"))
        self.assertGreater(node["due"], 0)
        self.subs.close()
        self.assertEqual(self.nodes()["w1"]["status"], "stopped")

    def test_persisted_and_restart_marks_stopped(self):
        self.subs.tool_use(sdk.ToolUseBlock(id="tu9", name="Agent", input={"description": "долгий", "run_in_background": True}))
        self.reg.flush()
        data = json.loads((self.root / "s1.json").read_text("utf-8"))
        self.assertEqual(data[0]["id"], "tu9")
        fresh = Registry(self.mgr, self.root)
        self.assertEqual(fresh.get("s1", "tu9")["status"], "stopped")

    def test_sidebar_branches_include_live_and_persisted_agents_only(self):
        self.reg.upsert("old", "delegate", source="delegation", status="completed")
        self.reg.upsert("shell-only", "bash", kind="shell")
        self.reg.flush()
        fresh = Registry(self.mgr, self.root)
        fresh.upsert("live", "agent")
        found = asyncio.run(fresh.subagent_sessions({"old", "shell-only", "live", "empty"}, {}))
        self.assertEqual(found, {"old", "live"})
        self.assertNotIn("old", fresh.nodes)

    def test_sidebar_ignores_foreign_smoke_and_worktree_history(self):
        from app.sessinfo import is_internal_workspace

        temp = Path(tempfile.gettempdir())
        data = self.root / "data"
        smoke = temp / "delegation-smoke-abc-123" / "project"
        self.assertTrue(is_internal_workspace(str(smoke), data))
        self.assertTrue(is_internal_workspace(str(data / "agents-smoke-abc" / "project"), data))
        self.assertTrue(is_internal_workspace(str(data / "delegation-worktrees" / "run" / "src"), data))
        self.assertFalse(is_internal_workspace(str(smoke), smoke.parent / "data"))
        self.assertFalse(is_internal_workspace(str(self.root / "delegation-smoke-abc" / "project"), data))
        self.assertFalse(is_internal_workspace(str(data / "workspaces" / "chat"), data))

    def test_sidebar_finds_historical_claude_agents(self):
        from unittest.mock import patch
        from app import claude_agents

        path = self.root / "project" / "old" / "subagents"
        path.mkdir(parents=True)
        (path / "agent-test.meta.json").write_text("{}", "utf-8")
        with patch.object(claude_agents, "_projects_dir", return_value=self.root):
            self.reg.loaders["claude"] = claude_agents.Loader()
            self.assertEqual(asyncio.run(self.reg.subagent_sessions({"old", "empty"}, {})), {"old"})


class CodexScannerTest(unittest.TestCase):
    """Разбор rollout-файлов Codex на синтетическом дереве: родитель + дочерний тред."""

    def test_scan(self):
        from app import codex_agents
        root = Path(tempfile.mkdtemp())
        parent, child = "01a235de-4cd7-7b73-99a1-a5fb0d824683", "01a235de-6197-76d1-bcdb-52718d9ac9b0"
        day = root / "sessions" / "2026" / "12" / "02"
        day.mkdir(parents=True)

        def line(t, payload):
            return json.dumps({"timestamp": "2026-12-02T08:28:16.000Z", "type": t, "payload": payload}) + "\n"
        (day / f"rollout-x-{parent}.jsonl").write_text(
            line("session_meta", {"id": parent, "source": "exec"})
            + line("event_msg", {"type": "item_completed", "thread_id": parent, "item": {
                "type": "SubAgentActivity", "id": "call_1", "kind": "started", "agent_thread_id": child,
                "agent_path": "/root/probe", "model": "gpt"}})
            + line("response_item", {"type": "agent_message", "author": "/root/probe", "recipient": "/root",
                                     "content": [{"type": "input_text", "text": "Message Type: FINAL_ANSWER\nPayload:\nPONG"}]})
            + line("event_msg", {"type": "item_completed", "thread_id": parent, "item": {
                "type": "SubAgentActivity", "id": "done", "kind": "completed", "agent_thread_id": child,
                "agent_path": "/root/probe"}}), "utf-8")
        (day / f"rollout-y-{child}.jsonl").write_text(
            line("session_meta", {"id": child, "agent_nickname": "Lagrange", "agent_path": "/root/probe",
                                  "source": {"subagent": {"thread_spawn": {"parent_thread_id": parent, "depth": 1}}}})
            + line("event_msg", {"type": "item_completed", "thread_id": parent, "item": {"type": "AgentMessage", "id": "inherited",
                                                                                          "content": [{"text": "чужое"}]}})
            + line("event_msg", {"type": "item_completed", "thread_id": child, "item": {
                "type": "CommandExecution", "id": "c1", "command": ["powershell.exe", "-Command", "echo hi"],
                "status": "completed", "aggregated_output": "hi", "exit_code": 0}})
            + line("event_msg", {"type": "item_completed", "thread_id": child, "item": {"type": "AgentMessage", "id": "m1",
                                                                                         "content": [{"text": "PONG"}]}}), "utf-8")
        old = codex_agents.CODEX_HOME
        codex_agents.CODEX_HOME = root
        codex_agents._paths.clear()
        codex_agents._misses.clear()
        try:
            self.assertEqual(codex_agents.Loader(None).parent_sessions({"chat": parent, "other": child}), {"chat"})
            actions = codex_agents.Scanner(parent).scan()
        finally:
            codex_agents.CODEX_HOME = old
        spawn = next(a for a in actions if a[0] == "spawn")
        self.assertEqual((spawn[1], spawn[2]["name"], spawn[3]), (child, "probe", True))
        items = [a[2] for a in actions if a[0] == "item"]
        self.assertEqual([i["id"] for i in items], ["c1", "m1"])  # унаследованный префикс отброшен
        self.assertEqual(items[0]["input"]["command"], "echo hi")
        fields = {}
        for a in actions:
            if a[0] == "node":
                fields.update(a[2])
        self.assertEqual((fields["name"], fields["summary"], fields["status"]), ("Lagrange", "PONG", "completed"))


if __name__ == "__main__":
    unittest.main()
