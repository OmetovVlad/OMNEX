"""Режим оркестратора в движках Codex и API-провайдеров: роли ведущего и исполнителя. Без сети и CLI."""
import asyncio
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.repositories.api_sessions import ApiSessionRepository
from app import api_tools, codex, codex_app, orchestrator, providers

ON = {"on": True, "model": "sonnet", "effort": "medium"}
OFF = {**ON, "on": False}
ASSIGN_SCHEMA = {"type": "object", "properties": {"tasks": {"type": "array", "items": {
    "type": "object", "properties": {"prompt": {"type": "string"}}, "required": ["prompt"]}}}, "required": ["tasks"]}
TOOLS = [{"name": "assign", "description": "Поручить", "inputSchema": ASSIGN_SCHEMA},
         {"name": "wait", "description": "Ждать", "inputSchema": {"type": "object", "properties": {}}}]


def fake_modules() -> dict:
    """app.team и app.team_mcp заменяем заглушками: проверяем только движки."""
    team_mcp = types.ModuleType("app.team_mcp")
    team_mcp.TOOLS = TOOLS
    team = types.ModuleType("app.team")
    team.Call = lambda **kwargs: SimpleNamespace(**kwargs)
    return {"app.team_mcp": team_mcp, "app.team": team}


def bridge(name: str) -> SimpleNamespace:
    return SimpleNamespace(mcp_config=lambda sid: {"command": name, "args": [sid], "env": {}})


def make_team(*workers: str) -> SimpleNamespace:
    return SimpleNamespace(is_worker=lambda sid: sid in workers, mcp_config=bridge("team").mcp_config,
                           call=AsyncMock(return_value={"reports": ["готово"]}), interrupt=MagicMock())


class Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.prefs = {"mode": "bypassPermissions", "model": None, "effort": None}
        self.team = make_team()
        for target in (patch.dict(sys.modules, fake_modules()),
                       patch.object(orchestrator, "lead_prompt", lambda engine, settings: f"ВЕДУЩИЙ {engine}", create=True),
                       patch.object(orchestrator, "LEAD_OFF", "РЕЖИМ ВЫКЛЮЧЕН", create=True)):
            target.start()
            self.addCleanup(target.stop)

    def mgr(self, **extra) -> SimpleNamespace:
        return SimpleNamespace(cfg=SimpleNamespace(data_dir=self.root, idle_timeout=30),
                               prefs=SimpleNamespace(get=lambda sid: dict(self.prefs)), team=self.team,
                               publish=lambda *a: None, publish_all=lambda *a: None, worker_done=lambda w: None,
                               hooks=None, conversations=None, **extra)

    async def cancel(self, worker):
        worker.task.cancel()
        await asyncio.gather(worker.task, return_exceptions=True)


class McpArgsTests(Base):
    def args(self, sid="chat") -> str:
        mgr = self.mgr(**{name: bridge(name) for name in ("browser", "delegation", "chat_files", "chat_history")})
        return "\n".join(codex.webapp_mcp_args(mgr, sid))

    def servers(self, text: str) -> set[str]:
        return {line.split(".")[1] for line in text.splitlines() if line.startswith("mcp_servers.")}

    def test_ordinary_chat_is_unchanged(self):
        for prefs in ({}, {"orchestrator": OFF}):
            self.prefs.update(prefs)
            text = self.args()
            self.assertEqual(self.servers(text), {"webapp_browser", "webapp_delegation", "webapp_chat", "webapp_chats"})
            self.assertNotIn("agents.enabled", text)

    def test_lead_gets_team_instead_of_delegation(self):
        self.prefs["orchestrator"] = ON
        text = self.args()
        self.assertEqual(self.servers(text), {"webapp_browser", "webapp_team", "webapp_chat", "webapp_chats"})
        self.assertIn("agents.enabled=false", text)
        self.assertIn("mcp_servers.webapp_team.tool_timeout_sec=1900", text)
        for tool in ("assign", "wait"):
            self.assertIn(f'mcp_servers.webapp_team.tools.{tool}.approval_mode="approve"', text)

    def test_worker_keeps_browser_only(self):
        self.team = make_team("w1")
        self.prefs["orchestrator"] = ON
        text = self.args("w1")
        self.assertEqual(self.servers(text), {"webapp_browser"})
        self.assertIn("agents.enabled=false", text)


class CodexTests(Base):
    async def asyncSetUp(self):
        account = SimpleNamespace(id="acc", home=self.root, process_env=lambda: {})
        store = codex.Store(self.root)
        mgr = self.mgr(codex=store, account_for=lambda *a: account, accounts=SimpleNamespace(prepare=lambda _: None),
                       codex_limits=SimpleNamespace(invalidate=lambda _: None))
        self.worker = codex_app.CodexAppWorker(mgr, "chat", store.create("chat", str(self.root)))
        self.worker.account = account
        self.worker.data["thread"] = "t1"
        self.addAsyncCleanup(self.cancel, self.worker)

    def test_lead_settings_in_every_mode(self):
        expected = {"bypassPermissions": ("danger-full-access", "dangerFullAccess", "untrusted"),
                    "default": ("read-only", "readOnly", "untrusted"),
                    "acceptEdits": ("read-only", "readOnly", "on-request"),
                    "plan": ("read-only", "readOnly", "never")}
        self.prefs["orchestrator"] = ON
        for mode, want in expected.items():
            self.prefs["mode"] = mode
            s = self.worker._settings()
            self.assertEqual((s["sandbox"], s["policy"]["type"], s["approval"]), want, mode)
        self.prefs.update(orchestrator=OFF, mode="default")
        self.assertEqual(self.worker._settings()["sandbox"], "workspace-write")
        self.prefs["mode"] = "bypassPermissions"
        self.assertEqual(self.worker._settings()["approval"], "never")

    async def test_lead_file_changes_are_declined_and_commands_allowed(self):
        self.prefs["orchestrator"] = ON
        for mode in ("bypassPermissions", "default", "acceptEdits", "plan"):
            self.prefs["mode"] = mode
            reply = await self.worker._approval(1, "item/fileChange/requestApproval", {"threadId": "t1"})
            self.assertEqual(reply, {"decision": "decline"}, mode)
        self.assertEqual(self.worker.items, [])  # без карточки пользователю
        self.prefs["mode"] = "bypassPermissions"
        reply = await self.worker._approval(2, "item/commandExecution/requestApproval", {"threadId": "t1"})
        self.assertEqual(reply, {"decision": "accept"})

    async def turn_params(self) -> dict:
        sent = []

        async def request(method, params, timeout=None):
            sent.append(params)
            self.worker._turn_future.set_result({"status": "completed"})
            return {"turn": {"id": "turn-1"}}

        with patch.object(self.worker, "_ensure_server", AsyncMock(return_value=SimpleNamespace(request=request))), \
                patch.object(self.worker, "_ensure_thread", AsyncMock(return_value="t1")), \
                patch.object(self.worker, "_after_turn", AsyncMock()):
            await self.worker._turn("привет", [])
        return sent[0]

    async def test_additional_context(self):
        self.assertNotIn("additionalContext", await self.turn_params())
        for settings, value in ((ON, "ВЕДУЩИЙ codex"), (OFF, "РЕЖИМ ВЫКЛЮЧЕН")):
            self.prefs["orchestrator"] = settings
            self.assertEqual((await self.turn_params())["additionalContext"],
                             {"omnex_orchestrator": {"kind": "application", "value": value}})

    async def test_server_restarts_when_role_changes(self):
        started = []

        class FakeServer:
            alive = True

            def __init__(self, args, *a, **kw):
                started.append(args)
                self.request = AsyncMock(return_value={})
                self.notify = self.kill = MagicMock()

        with patch.object(codex_app, "AppServer", FakeServer), patch.object(codex_app, "_codex_cmd", lambda _: ["codex"]), \
                patch.object(codex_app.addons, "codex_mcp", lambda: ([], {})):
            first = await self.worker._ensure_server()
            self.assertIs(await self.worker._ensure_server(), first)
            self.prefs["orchestrator"] = ON
            self.worker.child_turns = {"c": "1"}
            self.assertIs(await self.worker._ensure_server(), first)  # идут дочерние ходы
            self.worker.child_turns = {}
            lead = await self.worker._ensure_server()
            self.assertIsNot(lead, first)
            self.assertIn("agents.enabled=false", started[-1])
            self.assertIs(await self.worker._ensure_server(), lead)
            self.prefs["orchestrator"] = OFF
            self.assertIsNot(await self.worker._ensure_server(), lead)
            self.assertNotIn("agents.enabled=false", started[-1])

    def test_team_nodes_are_not_closed_with_codex(self):
        reg = MagicMock()
        reg.active.return_value = [{"id": i, "engine": "codex", "source": i} for i in ("team", "delegation", "own")]
        self.worker.mgr.agents = reg
        self.worker._close_children("stopped")
        self.assertEqual([call.args[1] for call in reg.upsert.call_args_list], ["own"])


class ApiToolsTests(Base):
    def test_tool_sets_of_three_roles(self):
        def names(**role):
            return {t["name"] for t in api_tools.definitions(**role)}

        plain = names()
        self.assertTrue({"Write", "Edit", "Chats"} <= plain)
        self.assertFalse({"Assign", "Wait"} & plain)
        self.assertEqual(names(lead=True), plain - {"Write", "Edit"} | {"Assign", "Wait"})
        self.assertEqual(names(worker=True), plain - {"Chats"})

    def test_nested_schema_reaches_both_protocols(self):
        tools = api_tools.definitions(lead=True)
        for protocol, get in (("openai", lambda t: t["function"]["parameters"]), ("anthropic", lambda t: t["input_schema"])):
            payloads = []

            def call(url, token, payload, cancel, timeout):
                payloads.append(payload)
                return SimpleNamespace(lines=lambda: iter(()))

            with patch("app.integrations.providers.StreamCall", call):
                providers.stream_step(protocol, "https://p.test", "k", "m", "s", [], [], 0, tools, None, None, [])
            names = [t["name"] for t in tools]
            self.assertEqual(get(payloads[0]["tools"][names.index("Assign")]), ASSIGN_SCHEMA)

    def test_edit_hint_only_with_edit(self):
        self.assertIn("правь через Edit", providers.system_prompt(str(self.root), api_tools.definitions()))
        self.assertNotIn("правь через Edit", providers.system_prompt(str(self.root), api_tools.definitions(lead=True)))


class ApiWorkerTests(Base):
    async def asyncSetUp(self):
        account = SimpleNamespace(id="api", name="Тест", base_url="https://p.test", token="k",
                                  models=[{"value": "vendor/model"}], manual_model_ids=[])
        store = ApiSessionRepository(self.root)
        mgr = self.mgr(api=store, account_for=lambda *a: account, api_protocols={}, api_no_tools=set())
        self.worker = providers.ApiWorker(mgr, "chat", store.create("chat", str(self.root)))
        self.addAsyncCleanup(self.cancel, self.worker)

    async def turn(self, *calls: tuple[str, dict]) -> list[tuple[str, list[str]]]:
        """Ход: модель вызывает calls, затем отвечает текстом. Возвращает (system, имена инструментов) запросов."""
        sent = []

        def stream_step(protocol, url, token, model, system, messages, images, turn_start, tools, *args):
            sent.append((system, [t["name"] for t in tools]))
            tool_calls = [{"id": f"c{i}", "name": n, "input": a} for i, (n, a) in enumerate(calls)] if len(sent) == 1 else []
            return {"text": "OK", "reasoning": "", "tool_calls": tool_calls, "usage": {}, "truncated": False}

        with patch.object(providers, "stream_step", stream_step):
            await self.worker._turn("задача", [])
        return sent

    def results(self) -> list[dict]:
        return [m for m in self.worker.data["messages"] if m["role"] == "tool"]

    async def test_lead_assigns_without_permission(self):
        self.prefs.update(orchestrator=ON, mode="default")
        tasks = [{"prompt": "сделай"}]
        sent = await self.turn(("Assign", {"tasks": tasks}))
        system, names = sent[0]
        self.assertTrue(system.endswith("\n\nВЕДУЩИЙ api"))
        self.assertIn("Assign", names)
        self.assertNotIn("Edit", names)
        call = self.team.call.await_args.args[0]
        self.assertEqual((call.sid, call.action, call.tasks), ("chat", "assign", tasks))
        result, = self.results()
        self.assertEqual((json.loads(result["content"]), result["is_error"]), ({"reports": ["готово"]}, False))
        self.assertNotIn("permission", [i["kind"] for i in self.worker.items])

    async def test_team_errors(self):
        self.prefs["orchestrator"] = ON
        self.team.call = AsyncMock(return_value={"error": "занято"})
        await self.turn(("Wait", {}))
        self.assertTrue(self.results()[-1]["is_error"])
        self.team.call = AsyncMock(side_effect=ValueError("плохое поручение"))
        await self.turn(("Assign", {}))
        self.assertEqual((self.results()[-1]["content"], self.results()[-1]["is_error"]), ("плохое поручение", True))

    async def test_lead_cannot_edit_even_in_bypass(self):
        self.prefs["orchestrator"] = ON
        await self.turn(("Write", {"file_path": "a.txt", "content": "x"}), ("Edit", {"file_path": "a.txt"}))
        self.assertEqual([(r["content"], r["is_error"]) for r in self.results()], [(orchestrator.EDIT_DENIED, True)] * 2)
        self.assertFalse((self.root / "a.txt").exists())

    async def test_worker_and_plain_chat(self):
        self.prefs["orchestrator"] = OFF
        system, names = (await self.turn())[0]
        self.assertNotIn("ВЕДУЩИЙ", system)
        self.assertIn("Edit", names)
        self.assertIn("Chats", names)
        self.team = self.worker.mgr.team = make_team("chat")
        self.prefs["orchestrator"] = ON
        system, names = (await self.turn())[0]
        self.assertNotIn("ВЕДУЩИЙ", system)
        self.assertNotIn("Chats", names)
        self.assertNotIn("Assign", names)

    async def test_interrupt_stops_team_before_waiting(self):
        order = []
        self.team.interrupt = MagicMock(side_effect=lambda sid: order.append(sid))
        self.worker.busy = True
        self.worker.calls = [SimpleNamespace(close=lambda: order.append("close"))]
        await self.worker.interrupt()
        self.assertEqual(order, ["chat", "close"])


if __name__ == "__main__":
    unittest.main()
