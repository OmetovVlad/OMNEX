"""Режим оркестратора: настройки чата и проекта, параметры сессии, запрет правок ведущему."""
import asyncio
import json
import os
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

ON = {"on": True, "engine": "claude", "account": None, "model": "sonnet", "effort": "medium"}
OFF = {**ON, "on": False}
MODELS = [{"value": "default", "supportedEffortLevels": ["low", "high"]},
          {"value": "opus", "supportedEffortLevels": ["low", "medium", "high"]},
          {"value": "sonnet", "resolvedModel": "claude-sonnet-5-6", "supportedEffortLevels": ["low", "medium", "high"]},
          {"value": "haiku", "supportedEffortLevels": None}]
CODEX_LIST = [{"value": "default", "supportedEffortLevels": ["low", "high"]},
              {"value": "gpt-mini", "supportedEffortLevels": ["low", "medium"]}]
API_LIST = [{"value": "vendor/model"}]


class SettingsTests(unittest.TestCase):
    def test_check_accepts_known_models_only(self):
        self.assertEqual(orchestrator.check({"on": True}, MODELS), {**ON, "effort": None})
        self.assertEqual(orchestrator.check(ON, MODELS), ON)
        self.assertEqual(orchestrator.check(ON, []), ON)  # список моделей ещё не загружен
        # у модели нет уровней размышления: выбор модели важнее
        self.assertEqual(orchestrator.check({**ON, "model": "haiku"}, MODELS)["effort"], None)
        for bad in ({}, {"on": "yes"}, {**ON, "model": "gpt"}, {**ON, "model": "default"}, {**ON, "effort": 5}, [], "on"):
            with self.assertRaises(ValueError):
                orchestrator.check(bad, MODELS)

    def test_old_settings_mean_claude_and_no_account(self):
        old = {"on": True, "model": "opus", "effort": "low"}
        self.assertEqual(orchestrator.clean(old), {**old, "engine": "claude", "account": None})
        self.assertEqual(orchestrator.clean({**old, "engine": None, "account": ""}), {**ON, **old})
        for bad in ({**ON, "engine": "gemini"}, {**ON, "account": 5},
                    {**ON, "engine": "codex", "model": ""}, {"on": True, "engine": "api"}):
            self.assertIsNone(orchestrator.clean(bad))

    def test_check_codex_and_api_models(self):
        codex = {**ON, "engine": "codex", "model": "gpt-mini"}
        self.assertEqual(orchestrator.check(codex, CODEX_LIST), codex)
        self.assertIsNone(orchestrator.check({**codex, "effort": "high"}, CODEX_LIST)["effort"])
        api = {**ON, "engine": "api", "account": "a_1", "model": "vendor/model"}
        self.assertEqual(orchestrator.check(api, API_LIST), {**api, "effort": None})
        with self.assertRaisesRegex(ValueError, "API-провайдера"):
            orchestrator.check({**api, "account": None}, API_LIST)
        for settings, models in ((codex, CODEX_LIST), (api, API_LIST)):
            with self.assertRaisesRegex(ValueError, "из списка"):
                orchestrator.check({**settings, "model": "unknown"}, models)
            off = {**settings, "on": False, "account": None, "model": "unknown"}
            self.assertEqual(orchestrator.check(off, models), off)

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
    async def decide(self, tool, data, model="sonnet", native=True, **event):
        with tempfile.TemporaryDirectory() as home:
            data = {k: v.replace("~", home) if isinstance(v, str) else v for k, v in data.items()}
            check = orchestrator.guard(model, Path(home), native)
            result = await check({"tool_name": tool, "tool_input": data, **event}, None, None)
        return result.get("hookSpecificOutput") or {}

    async def test_lead_cannot_edit_project_but_worker_can(self):
        for tool, key in (("Edit", "file_path"), ("Write", "file_path"), ("NotebookEdit", "notebook_path")):
            self.assertEqual((await self.decide(tool, {key: str(Path.cwd() / "app.py")}))["permissionDecision"], "deny")
            self.assertEqual(await self.decide(tool, {key: str(Path.cwd() / "app.py")}, agent_id="a1"), {})
        for path in ("app.py", "~/../app.py", None):  # относительный путь, выход из папки аккаунта, нет пути
            self.assertEqual((await self.decide("Write", {"file_path": path}))["permissionDecision"], "deny")

    async def test_subagents_of_lead_with_omnex_executors_only_read(self):
        sub = {"native": False, "agent_id": "a1"}
        for tool, key in (("Edit", "file_path"), ("Write", "file_path"), ("NotebookEdit", "notebook_path")):
            result = await self.decide(tool, {key: str(Path.cwd() / "app.py")}, **sub)
            self.assertEqual((result["permissionDecision"], result["permissionDecisionReason"]),
                             ("deny", orchestrator.SUBAGENT_DENIED))
            self.assertEqual(await self.decide(tool, {key: "~/plans/plan.md"}, **sub), {})
        for data in ({"subagent_type": "Explore"}, {"subagent_type": "fork"}):
            self.assertEqual(await self.decide("Agent", data, **sub), {})
        # сам ведущий получает прежний отказ
        result = await self.decide("Edit", {"file_path": str(Path.cwd() / "app.py")}, native=False)
        self.assertEqual(result["permissionDecisionReason"], orchestrator.EDIT_DENIED)

    async def test_options_pass_pair_kind_to_guard(self):
        event = {"tool_name": "Write", "tool_input": {"file_path": str(Path.cwd() / "app.py")}, "agent_id": "a1"}
        with tempfile.TemporaryDirectory() as home:
            for native in (True, False):
                hooks = orchestrator.options(ON, Path(home), native=native)["hooks"]["PreToolUse"][0].hooks
                self.assertEqual(await hooks[0](event, None, None) == {}, native)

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

        for p in (patch("app.runtime.claude.cli_binary", return_value="claude"),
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

    def lead_of(self, chat, engine):
        return self.mgr.prefs.get(chat.data["agents"][engine]["sid"]).get("orchestrator")

    async def test_codex_chat_turns_mode_on(self):
        chat = self.mgr.conversations.create("codex", str(self.folder), "codex")
        lead = {**ON, "engine": "codex", "model": "gpt-mini"}
        with patch("app.runner.codex_models", return_value=CODEX_LIST):
            prefs = await self.mgr.set_prefs(chat.sid, None, None, lead=lead)
        self.assertEqual(prefs["orchestrator"], lead)

    async def test_api_executor_uses_models_of_its_account(self):
        with patch("app.integrations.providers.fetch_models", return_value=API_LIST):
            account = await self.mgr.accounts.create_api("Провайдер", "https://provider.test/v1", "test-token")
        chat = self.chat()
        lead = {**ON, "engine": "api", "account": account.id, "model": "vendor/model"}
        with patch("app.runner.providers.model_list", return_value=API_LIST):
            with self.assertRaisesRegex(ValueError, "API-провайдера"):
                await self.mgr.set_prefs(chat.sid, None, None, lead={**lead, "account": None})
            with self.assertRaisesRegex(ValueError, "из списка"):
                await self.mgr.set_prefs(chat.sid, None, None, lead={**lead, "model": "unknown"})
            prefs = await self.mgr.set_prefs(chat.sid, None, None, lead=lead)
        self.assertEqual(prefs["orchestrator"], {**lead, "effort": None})

    async def test_mode_is_shared_by_agents_of_chat(self):
        chat = self.chat()
        await self.mgr.set_prefs(chat.sid, None, None, lead=ON)
        chat.ensure_agent("codex")
        self.assertEqual(self.lead_of(chat, "codex"), ON)
        await self.mgr.set_prefs(chat.sid, None, None, lead={**ON, "model": "haiku"})
        for engine in ("claude", "codex"):
            self.assertEqual(self.lead_of(chat, engine)["model"], "haiku")
        # выключенный режим тоже наследуется и не заменяется настройкой проекта
        self.mgr.projects.set_orchestrator(self.project["id"], ON)
        await self.mgr.set_prefs(chat.sid, None, None, lead=OFF)
        with patch("app.integrations.providers.fetch_models", return_value=API_LIST):
            await self.mgr.accounts.create_api("Провайдер", "https://provider.test/v1", "test-token")
        chat.ensure_agent("api")
        self.assertEqual(self.lead_of(chat, "api"), OFF)

    async def test_other_agent_worker_gets_new_mode(self):
        chat = self.chat()
        chat.ensure_agent("codex")
        worker = self.mgr.workers[chat.data["agents"]["claude"]["sid"]] = AsyncMock()
        self.addCleanup(self.mgr.workers.clear)
        chat.data["engine"] = "codex"  # текущий агент — Codex, воркер Claude остаётся «чужим»
        await self.mgr.set_prefs(chat.sid, None, None, lead=ON)
        worker.apply_prefs.assert_awaited_once_with(None, None, effort_changed=True)
        await self.mgr.set_prefs(chat.sid, None, None, lead=ON)  # настройка не изменилась
        worker.apply_prefs.assert_awaited_once()

    async def test_new_codex_chat_of_project_starts_with_mode(self):
        self.mgr.projects.set_orchestrator(self.project["id"], ON)
        chat = self.mgr.conversations.create("codex", str(self.folder), "codex", project_id=self.project["id"])
        self.assertEqual(chat.snapshot()["prefs"]["orchestrator"], ON)

    async def test_codex_exec_has_no_mode(self):
        self.mgr.projects.set_orchestrator(self.project["id"], ON)
        with patch.dict(os.environ, {"CODEX_TRANSPORT": "exec"}):
            chat = self.mgr.conversations.create("codex", str(self.folder), "codex", project_id=self.project["id"])
            self.assertIsNone(self.lead_of(chat, "codex"))
            with self.assertRaisesRegex(ValueError, "app-server"):
                await self.mgr.set_prefs(chat.sid, None, None, lead=ON)
            prefs = await self.mgr.set_prefs(chat.sid, None, None, lead=OFF)
        self.assertEqual(prefs["orchestrator"], OFF)

    async def test_moved_chat_keeps_mode(self):
        chat = self.chat()
        await self.mgr.set_prefs(chat.sid, None, None, lead=ON)
        chat._restart_claude(chat.data["agents"]["claude"])
        self.assertEqual(chat.snapshot()["prefs"]["orchestrator"], ON)


if __name__ == "__main__":
    unittest.main()
