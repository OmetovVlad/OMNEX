"""Проверка удаления в режиме «Без подтверждений»: python -m unittest scripts/test_removal_permission.py"""
import asyncio
import unittest
from types import SimpleNamespace

import claude_agent_sdk as sdk

from app import runner

REASONS = (
    "Dangerous rm operation on critical path: /d/tmp-check",
    "Dangerous rmdir operation on critical path: /d/tmp",
    "Dangerous rm operation not ruled out — the shell may read this command differently than it was parsed",
    "Dangerous rm operation on 'full/*': Claude Code can't follow the directory changes in this command",
)


class RemovalPermissionTests(unittest.IsolatedAsyncioTestCase):
    def worker(self, mode="bypassPermissions", cli_mode="bypassPermissions"):
        w = runner.Worker.__new__(runner.Worker)
        w.sid, w.client, w.cli_mode, w.perms, w.asked = "s", None, cli_mode, {}, []
        w.mgr = SimpleNamespace(prefs=SimpleNamespace(get=lambda _: {"mode": mode}), hooks=None,
                                publish_all=lambda _: None)
        w._add = lambda item: w.asked.append(item) or item
        w._patch = lambda *_a, **_k: None
        return w

    async def ask(self, w, tool="Bash", reason=REASONS[0], agent=None):
        """Ответ callback; запрос, дошедший до пользователя, отклоняется."""
        ctx = sdk.ToolPermissionContext(tool_use_id="t", decision_reason=reason, agent_id=agent)
        task = asyncio.create_task(w._can_use_tool(tool, {"command": "rm -rf /d/tmp-check"}, ctx))
        await asyncio.sleep(0)
        for token in list(w.perms):
            w.resolve(token, "deny", None, None)
        return await asyncio.wait_for(task, 5)

    async def test_removal_is_allowed_without_question(self):
        for reason in REASONS:
            for agent in (None, "sub"):
                w = self.worker()
                self.assertIsInstance(await self.ask(w, reason=reason, agent=agent), sdk.PermissionResultAllow)
                self.assertEqual(w.asked, [])

    async def test_other_modes_still_ask(self):
        for mode, cli_mode in (("default", "default"), ("acceptEdits", "acceptEdits"), ("plan", "plan"),
                               ("bypassPermissions", "plan"), ("default", "bypassPermissions")):
            w = self.worker(mode, cli_mode)
            self.assertIsInstance(await self.ask(w), sdk.PermissionResultDeny)
            self.assertEqual(len(w.asked), 1, (mode, cli_mode))

    async def test_other_requests_still_ask(self):
        for tool, reason in (("AskUserQuestion", None), ("ExitPlanMode", None), ("Bash", None),
                             ("Bash", "Permission rule 'Bash(git push:*)' requires approval"),
                             ("mcp__x__pay", REASONS[0])):
            w = self.worker()
            self.assertIsInstance(await self.ask(w, tool, reason), sdk.PermissionResultDeny)
            self.assertEqual(len(w.asked), 1, (tool, reason))

    async def test_cli_mode_follows_messages_and_switches(self):
        w = self.worker(cli_mode=None)
        w.mgr.agents = None
        w._emit, w.state = lambda *_: None, dict
        w.subagents = SimpleNamespace()
        w.last_output = 0.0
        w._handle(sdk.SystemMessage(subtype="status", data={"permissionMode": "plan"}))
        self.assertEqual(w.cli_mode, "plan")
        w._handle(sdk.SystemMessage(subtype="status", data={"status": "compacting"}))
        self.assertEqual(w.cli_mode, "plan")
        w._handle(sdk.SystemMessage(subtype="init", data={"permissionMode": "bypassPermissions", "session_id": "s"}))
        self.assertEqual(w.cli_mode, "bypassPermissions")

        async def switched(_mode):
            pass
        w.client = SimpleNamespace(set_permission_mode=switched)
        await w.apply_prefs(None, "default")
        self.assertEqual(w.cli_mode, "default")


if __name__ == "__main__":
    unittest.main()
