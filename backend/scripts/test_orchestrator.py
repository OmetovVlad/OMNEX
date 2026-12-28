"""Режим оркестратора: настройки чата и проекта, параметры сессии, запрет правок ведущему."""
import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import claude_agent_sdk as sdk
from app import orchestrator
from app.config import Config
from app.runner import Conn, Manager
from test_background_turns import FakeCLI

ON = {"on": True, "model": "sonnet", "effort": "medium"}
OFF = {**ON, "on": False}
MODELS = [{"value": "default", "supportedEffortLevels": ["low", "high"]},
          {"value": "opus", "supportedEffortLevels": ["low", "medium", "high"]},
          {"value": "sonnet", "resolvedModel": "claude-sonnet-5-6", "supportedEffortLevels": ["low", "medium", "high"]},
          {"value": "haiku", "supportedEffortLevels": None}]


class SettingsTests(unittest.TestCase):
    def test_check_accepts_known_models_only(self):
        self.assertEqual(orchestrator.check({"on": True}, MODELS), {"on": True, "model": "sonnet", "effort": None})
        self.assertEqual(orchestrator.check(ON, MODELS), ON)
        self.assertEqual(orchestrator.check(ON, []), ON)  # список моделей ещё не загружен
        # у модели нет уровней размышления: выбор модели важнее
        self.assertEqual(orchestrator.check({**ON, "model": "haiku"}, MODELS)["effort"], None)
        for bad in ({}, {"on": "yes"}, {**ON, "model": "gpt"}, {**ON, "model": "default"}, {**ON, "effort": 5}, [], "on"):
            with self.assertRaises(ValueError):
                orchestrator.check(bad, MODELS)

    def test_options_of_untouched_off_and_on(self):
        home = Path("C:/home") if sys.platform == "win32" else Path("/home")
        self.assertEqual(orchestrator.options(None, home), {})
        off = orchestrator.options(OFF, home)
        self.assertEqual(off, {"system_prompt": {"type": "custom", "prompt": "", "snapshot": False}})
        on = orchestrator.options({**ON, "effort": "low"}, home)
        self.assertIs(on["system_prompt"]["snapshot"], False)
        self.assertIn("оркестратора", on["system_prompt"]["prompt"])
        worker = on["agents"][orchestrator.WORKER]
        self.assertEqual((worker.model, worker.effort), ("sonnet", "low"))
        self.assertIn("Agent", worker.disallowedTools)
        self.assertEqual(on["hooks"]["PreToolUse"][0].on_failure, "block")


class GuardTests(unittest.IsolatedAsyncioTestCase):
    async def decide(self, tool, data, model="sonnet", **event):
        with tempfile.TemporaryDirectory() as home:
            data = {k: v.replace("~", home) if isinstance(v, str) else v for k, v in data.items()}
            result = await orchestrator.guard(model, Path(home))({"tool_name": tool, "tool_input": data, **event}, None, None)
        return result.get("hookSpecificOutput") or {}

    async def test_lead_cannot_edit_project_but_worker_can(self):
        for tool, key in (("Edit", "file_path"), ("Write", "file_path"), ("NotebookEdit", "notebook_path")):
            self.assertEqual((await self.decide(tool, {key: str(Path.cwd() / "app.py")}))["permissionDecision"], "deny")
            self.assertEqual(await self.decide(tool, {key: str(Path.cwd() / "app.py")}, agent_id="a1"), {})
        for path in ("app.py", "~/../app.py", None):  # относительный путь, выход из папки аккаунта, нет пути
            self.assertEqual((await self.decide("Write", {"file_path": path}))["permissionDecision"], "deny")

    async def test_lead_keeps_own_plans_and_memory(self):
        self.assertEqual(await self.decide("Write", {"file_path": "~/plans/plan.md"}), {})
        self.assertEqual(await self.decide("Edit", {"file_path": "~/projects/x/memory/MEMORY.md"}), {})

    async def test_builtin_subagents_do_not_run_at_lead_price(self):
        for kind in ({}, {"subagent_type": "Explore"}, {"subagent_type": "general-purpose"}):
            result = await self.decide("Agent", {"prompt": "x", **kind})
            self.assertEqual(result["updatedInput"], {"prompt": "x", **kind, "model": "sonnet"})
        self.assertEqual((await self.decide("Agent", {"subagent_type": "fork"}))["permissionDecision"], "deny")
        # исполнитель, свой агент пользователя и явно выбранная модель остаются как есть
        for data in ({"subagent_type": "worker"}, {"subagent_type": "my-reviewer"}, {"subagent_type": "Explore", "model": "haiku"}):
            self.assertEqual(await self.decide("Agent", data), {})
        # полный id модели параметр model у Agent не принимает
        self.assertEqual(await self.decide("Agent", {"subagent_type": "Explore"}, model="claude-sonnet-5"), {})


class SessionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        cfg = SimpleNamespace(data_dir=self.root / "data", project_roots=(str(self.root),), model=None,
                              permission_mode="default", cli_path=None, idle_timeout=30.0)
        cfg.path_allowed = lambda path: Config.path_allowed(cfg, path)
        cfg.data_dir.mkdir()
        (cfg.data_dir / "models.json").write_text(json.dumps(MODELS), "utf-8")
        self.connections = connections = []

        class CLI(FakeCLI):
            def __init__(self, options=None):
                super().__init__(options)
                connections.append(options)

        for p in (patch("app.runner.cli_binary", return_value="claude"),
                  patch("app.runner.sessinfo.get_session_info", return_value=None),
                  patch("app.chat_titles.suggest", new=AsyncMock(return_value=None)),
                  patch.object(sdk, "ClaudeSDKClient", CLI)):
            p.start()
            self.addCleanup(p.stop)
        self.mgr = Manager(cfg)
        self.addAsyncCleanup(self.mgr.shutdown)
        self.folder = self.root / "demo"
        self.folder.mkdir()
        self.project = self.mgr.projects.create("Демо", [str(self.folder)])

    def chat(self, sid="chat", **kw):
        return self.mgr.conversations.create(sid, str(self.folder), "claude", project_id=self.project["id"], **kw)

    async def until(self, condition):
        async with asyncio.timeout(5):
            while not condition():
                await asyncio.sleep(.01)

    async def say(self, chat, text):
        await self.mgr.send(chat.sid, text, None)
        await self.until(lambda: any(text in t for cli in FakeCLI.instances for t in cli.received) and not chat.busy)

    async def test_project_default_applies_to_new_chats_only(self):
        old = self.chat("old")
        self.mgr.projects.set_orchestrator(self.project["id"], ON)
        self.assertNotIn("orchestrator", old.snapshot()["prefs"])
        self.assertEqual(self.chat("new").snapshot()["prefs"]["orchestrator"], ON)
        # проект выбран в уже открытом пустом чате
        draft = self.mgr.conversations.create("draft", None, "claude")
        self.assertNotIn("orchestrator", draft.snapshot()["prefs"])
        draft.set_folder(str(self.folder), self.project["id"])
        self.assertEqual(draft.snapshot()["prefs"]["orchestrator"], ON)
        # настройка переживает перезапуск сервера, выключенная не хранится
        restored = type(self.mgr.projects)(self.mgr.cfg)
        self.assertEqual(restored.get(self.project["id"])["orchestrator"], ON)
        self.assertIsNone(self.mgr.projects.set_orchestrator(self.project["id"], OFF)["orchestrator"])
        self.assertNotIn("orchestrator", self.chat("after").snapshot()["prefs"])

    async def test_toggle_reconnects_session_with_new_options(self):
        chat = self.chat()
        await self.say(chat, "первое")
        self.assertIsNone(self.connections[-1].system_prompt)
        self.assertIsNone(self.connections[-1].agents)
        await self.mgr.set_prefs(chat.sid, None, None, lead=OFF)  # выключенный режим сессию не трогает
        await self.say(chat, "второе")
        self.assertEqual(len(self.connections), 1)
        await self.mgr.set_prefs(chat.sid, None, None, lead=ON)
        await self.say(chat, "третье")
        self.assertEqual(len(self.connections), 2)
        self.assertEqual(self.connections[-1].agents["worker"].model, "sonnet")
        await self.mgr.set_prefs(chat.sid, None, None, lead=OFF)
        await self.say(chat, "четвёртое")
        self.assertEqual(len(self.connections), 3)
        self.assertEqual(self.connections[-1].system_prompt, {"type": "custom", "prompt": "", "snapshot": False})
        self.assertIsNone(self.connections[-1].agents)

    async def test_new_settings_wait_for_background_workers(self):
        chat = self.chat()
        await self.mgr.set_prefs(chat.sid, None, None, lead=ON)
        await self.say(chat, "первое")
        child = chat.ensure_agent("claude")
        self.mgr.agents.upsert(child, "w1", kind="agent", status="running", background=True)
        await self.mgr.set_prefs(chat.sid, None, None, lead={**ON, "model": "haiku"})
        await self.say(chat, "второе")
        self.assertEqual(len(self.connections), 1)  # переподключение убило бы исполнителя
        self.mgr.agents.upsert(child, "w1", status="completed")
        await self.say(chat, "третье")
        self.assertEqual(len(self.connections), 2)
        self.assertEqual(self.connections[-1].agents["worker"].model, "haiku")

    async def test_only_claude_chats(self):
        chat = self.mgr.conversations.create("codex", str(self.folder), "codex")
        with patch("app.runner.codex_models", return_value=[]), self.assertRaisesRegex(ValueError, "только с Claude"):
            await self.mgr.set_prefs(chat.sid, None, None, lead=ON)

    async def test_moved_chat_keeps_mode(self):
        chat = self.chat()
        await self.mgr.set_prefs(chat.sid, None, None, lead=ON)
        chat._restart_claude(chat.data["agents"]["claude"])
        self.assertEqual(chat.snapshot()["prefs"]["orchestrator"], ON)


if __name__ == "__main__":
    unittest.main()
