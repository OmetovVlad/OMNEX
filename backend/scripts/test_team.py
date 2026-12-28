"""Исполнители OMNEX режима оркестратора (team.py): поручения, доработка, остановка, разрешения, видимость."""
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
from app import orchestrator, team, team_mcp
from app.config import Config
from app.runner import Manager, Worker
from test_background_turns import FakeCLI

CODEX = {"on": True, "engine": "codex", "account": None, "model": "gpt-mini", "effort": "medium"}
CLAUDE = {"on": True, "engine": "claude", "account": None, "model": "sonnet", "effort": "medium"}
CLAUDE_MODELS = [{"value": "sonnet", "supportedEffortLevels": ["low", "medium", "high"]}]
CODEX_MODELS = [{"value": "default", "supportedEffortLevels": ["low"]},
                {"value": "gpt-mini", "supportedEffortLevels": ["low", "medium"]},
                {"value": "gpt-big", "supportedEffortLevels": ["high"]}]


async def answer(worker, text):
    """Обычный ход исполнителя: один инструмент, ответ, итог."""
    title = text.split("Поручение «")[1].split("»")[0] if "Поручение «" in text else text
    worker._add({"kind": "tool", "id": worker.new_id(), "name": "Read", "input": {"file_path": "a.py"}, "result": None})
    worker._add({"kind": "text", "id": worker.new_id(), "text": f"отчёт: {title}"})
    worker.result()


class FakeWorker:
    """Поддельная сессия любого движка: ход исполнителя задаёт script, ведущий занят до release."""
    script = staticmethod(answer)
    release: asyncio.Event
    made: list = []

    def __init__(self, mgr, sid, data_or_cwd, new=False, base=None):
        self.mgr, self.sid = mgr, sid
        self.cwd = data_or_cwd["cwd"] if isinstance(data_or_cwd, dict) else data_or_cwd
        self.data = data_or_cwd if isinstance(data_or_cwd, dict) else None
        self.items, self.index, self.texts, self.perms = [], {}, [], {}
        self.queue = asyncio.Queue()
        self.busy = self.closing = False
        self.model, self.context, self.client, self.turn, self.count = None, None, None, None, 0
        self.account = mgr.account_for(sid, mgr.engine_of(sid))
        self.task = asyncio.create_task(self.main())
        FakeWorker.made.append(self)

    def new_id(self):
        self.count += 1
        return f"{self.sid}-{self.count}"

    def _emit(self, ev):
        self.mgr.publish(self.sid, {"type": "event", "sid": self.sid, "seq": 1, "ev": ev})

    def _add(self, item):
        self.items.append(item)
        self.index[item["id"]] = item
        self._emit({"op": "add", "item": item})
        return item

    def _patch(self, item_id, **fields):
        if item := self.index.get(item_id):
            item.update(fields)
            self._emit({"op": "patch", "id": item_id, "set": fields})

    def result(self, **fields):
        self._add({"kind": "result", "id": self.new_id(), "is_error": False,
                   "usage": {"input_tokens": 10, "output_tokens": 5}, **fields})

    def state(self):
        return {"running": self.busy, "queued": self.queue.qsize(), "model": None, "context": None, "started": None}

    def snapshot(self):
        return {"type": "snapshot", "sid": self.sid, "items": list(self.items), "state": self.state(), "prefs": {}}

    def send(self, text, images, **_):
        self.texts.append(text)
        self._add({"kind": "user", "id": self.new_id(), "text": text})
        self.queue.put_nowait(text)

    async def main(self):
        try:
            while True:
                text = await self.queue.get()
                if text is None:
                    continue
                self.busy = True
                self._emit({"op": "state", **self.state()})
                if self.mgr.team.is_worker(self.sid):
                    self.turn = asyncio.create_task(FakeWorker.script(self, text))
                else:
                    self.turn = asyncio.create_task(FakeWorker.release.wait())
                await asyncio.wait({self.turn})
                if not self.turn.cancelled() and self.turn.exception():
                    self._add({"kind": "error", "id": self.new_id(), "text": str(self.turn.exception())})
                self.busy = False
                self._emit({"op": "state", **self.state()})
        finally:
            if self.turn:
                self.turn.cancel()
            self.mgr.worker_done(self)

    async def stop(self):
        if self.turn:
            self.turn.cancel()

    async def apply_prefs(self, model, mode, effort_changed=False):
        pass

    def resolve(self, token, choice, message, updated_input):
        future = self.perms.pop(token, None)
        if future is None:
            return False
        future.set_result(choice)
        return True


def task(title, prompt="сделай", **kw):
    return {"title": title, "prompt": prompt, **kw}


class TeamTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        cfg = self.cfg = SimpleNamespace(data_dir=self.root / "data", project_roots=(str(self.root),), model=None,
                                         permission_mode="default", cli_path=None, idle_timeout=30.0)
        cfg.path_allowed = lambda path: Config.path_allowed(cfg, path)
        cfg.data_dir.mkdir()
        (cfg.data_dir / "models.json").write_text(json.dumps(CLAUDE_MODELS), "utf-8")
        for p in (patch("app.runner.cli_binary", return_value="claude"),
                  patch("app.runner.sessinfo.get_session_info", return_value=None),
                  patch("app.chat_titles.suggest", new=AsyncMock(return_value=None)),
                  patch("app.runner.codex_models", return_value=CODEX_MODELS),
                  patch("app.runner.make_codex_worker", FakeWorker),
                  patch.object(sdk, "ClaudeSDKClient", FakeCLI)):
            p.start()
            self.addCleanup(p.stop)
        FakeCLI.instances, FakeWorker.made, FakeWorker.script = [], [], staticmethod(answer)
        FakeWorker.release = asyncio.Event()
        self.folder = self.root / "demo"
        self.folder.mkdir()
        self.mgr = Manager(cfg)
        self.addAsyncCleanup(self.shutdown)

    async def shutdown(self):
        FakeWorker.release.set()
        await self.mgr.shutdown()

    async def until(self, condition):
        async with asyncio.timeout(5):
            while not condition():
                await asyncio.sleep(.01)

    def fake_claude(self):
        p = patch("app.runner.Worker", FakeWorker)
        p.start()
        self.addCleanup(p.stop)

    async def lead(self, settings=CODEX, engine="claude", sid="chat"):
        """Чат с занятым ведущим; возвращает (чат, sid его сессии)."""
        chat = self.mgr.conversations.create(sid, str(self.folder), engine)
        await self.mgr.set_prefs(chat.sid, None, None, lead=settings)
        await self.mgr.send(chat.sid, "задача", None)
        child = chat.data["agents"][engine]["sid"]
        await self.until(lambda: (w := self.mgr.workers.get(child)) is not None and w.busy)
        return chat, child

    def call(self, lead, *tasks, action="assign"):
        return self.mgr.team.call(team.Call(sid=lead, action=action, tasks=list(tasks)))

    def node(self, result):
        lead = self.mgr.team.records[result["id"]]["home"]
        return self.mgr.agents.get(lead, result["id"])

    def worker_of(self, sid):
        return next(w for w in reversed(FakeWorker.made) if w.sid == sid)

    async def test_claude_lead_session_options(self):
        connections = []

        class CLI(FakeCLI):
            def __init__(self, options=None):
                super().__init__(options)
                connections.append(options)

        with patch.object(sdk, "ClaudeSDKClient", CLI):
            chat = self.mgr.conversations.create("chat", str(self.folder), "claude")
            await self.mgr.set_prefs(chat.sid, None, None, lead=CODEX)
            await self.mgr.send(chat.sid, "привет", None)
            await self.until(lambda: connections and not chat.busy)
        options = connections[-1]
        self.assertIn(team.SERVER, options.mcp_servers)
        self.assertNotIn("webapp_delegation", options.mcp_servers)
        self.assertIsNone(options.agents)
        self.assertIn("mcp__webapp_team__assign", options.system_prompt["prompt"])
        worker = self.mgr.workers[chat.data["agents"]["claude"]["sid"]]
        allowed = await worker._can_use_tool("mcp__webapp_team__assign", {}, None)
        self.assertIsInstance(allowed, sdk.PermissionResultAllow)

    async def test_codex_lead_with_claude_executor_on_real_worker(self):
        connections = []

        class CLI(FakeCLI):
            def __init__(self, options=None):
                super().__init__(options)
                connections.append(options)

        with patch.object(sdk, "ClaudeSDKClient", CLI):
            _, lead = await self.lead(CLAUDE, engine="codex")
            result = (await self.call(lead, task("раз")))["results"][0]
        self.assertEqual(result["status"], "completed", result)
        self.assertIn("Ответ: Ты исполнитель", result["report"])
        options = connections[-1]
        self.assertEqual(options.disallowed_tools, ["Agent", "Task", "AskUserQuestion"])
        for server in (team.SERVER, "webapp_delegation", "webapp_chat", "webapp_chats"):
            self.assertNotIn(server, options.mcp_servers)
        self.assertEqual((options.model, options.effort), ("sonnet", "medium"))
        self.assertIsInstance(self.mgr.workers[result["id"]], Worker)

    async def test_parallel_assign_revision_and_close_after_turn(self):
        started, both = [], asyncio.Event()

        async def together(worker, text):
            started.append(worker.sid)
            if len(started) >= 2:
                both.set()
            await both.wait()  # по очереди этот ход не закончился бы
            await answer(worker, text)

        FakeWorker.script = staticmethod(together)
        self.fake_claude()
        chat, lead = await self.lead()
        first, second = (await self.call(lead, task("раз"), task("два")))["results"]
        self.assertEqual([first["worker"], second["worker"]], ["w1", "w2"])
        self.assertEqual([first["report"], second["report"]], ["отчёт: раз", "отчёт: два"])
        worker = self.worker_of(first["id"])
        self.assertTrue(worker.texts[0].startswith(orchestrator.WORKER_PROMPT))
        self.assertEqual(self.mgr.prefs.get(first["id"])["model"], "gpt-mini")
        node = self.node(first)
        self.assertEqual((node["status"], node["source"], node["name"]), ("completed", "team", "Исполнитель 1"))
        self.assertEqual((node["usage"]["total_tokens"], node["usage"]["tool_uses"]), (15, 1))
        self.assertEqual([i["kind"] for i in node["feed"]], ["tool", "text"])
        self.assertNotIn(first["id"], self.mgr.running())

        again = (await self.call(lead, task("раз", "исправь", worker="w1")))["results"][0]
        self.assertEqual((again["id"], again["status"], again["report"]), (first["id"], "completed", "отчёт: исправь"))
        self.assertEqual(worker.texts[-1], "исправь")
        node = self.node(again)
        self.assertEqual((node["usage"]["total_tokens"], node["usage"]["tool_uses"]), (30, 2))
        self.assertEqual(node["summary"], "отчёт: исправь")
        self.assertEqual([i["kind"] for i in node["feed"]], ["tool", "text", "user", "tool", "text"])

        FakeWorker.release.set()  # конец хода ведущего закрывает процессы исполнителей
        await self.until(lambda: not chat.busy and first["id"] not in self.mgr.workers
                         and second["id"] not in self.mgr.workers)

    async def test_extra_tasks_wait_for_free_slot(self):
        gate = asyncio.Event()

        async def gated(worker, text):
            await gate.wait()
            await answer(worker, text)

        FakeWorker.script = staticmethod(gated)
        self.fake_claude()
        _, lead = await self.lead()
        call = asyncio.create_task(self.call(lead, *(task(f"п{i}") for i in range(6))))
        await self.until(lambda: len(self.mgr.team.active) == 6
                         and sum(w.busy for w in FakeWorker.made if w.sid != lead) == 4)
        statuses = [self.mgr.agents.get(lead, sid)["status"] for sid in self.mgr.team.active]
        self.assertEqual(statuses, ["running"] * 4 + ["pending"] * 2)
        gate.set()
        self.assertEqual({r["status"] for r in (await call)["results"]}, {"completed"})

    async def test_bad_calls_start_nothing(self):
        self.fake_claude()
        _, lead = await self.lead()
        for tasks, message in (([task("а"), task("б", worker="w9")], "Неизвестный исполнитель"),
                               ([task("а"), task("б", model="нет")], "gpt-mini, gpt-big"),
                               ([task("а")] * 9, "от 1 до 8"), ([], "от 1 до 8"), ([task(" ")], "название")):
            with self.assertRaisesRegex(ValueError, message):
                await self.call(lead, *tasks)
        self.assertEqual((self.mgr.team.records, self.mgr.team.active), ({}, {}))
        self.assertEqual(len(FakeWorker.made), 1)  # только ведущий
        await self.mgr.set_prefs("chat", None, "plan")
        with self.assertRaisesRegex(ValueError, "Режим планирования"):
            await self.call(lead, task("а"))

    async def test_failed_task_keeps_others(self):
        async def script(worker, text):
            if "плохо" in text:
                raise RuntimeError("провайдер упал")
            await answer(worker, text)

        FakeWorker.script = staticmethod(script)
        self.fake_claude()
        _, lead = await self.lead()
        bad, good = (await self.call(lead, task("плохо"), task("ок")))["results"]
        self.assertEqual((bad["status"], good["status"]), ("failed", "completed"))
        self.assertIn("провайдер упал", bad["report"])

    async def hang(self):
        async def forever(worker, text):
            await asyncio.Event().wait()

        FakeWorker.script = staticmethod(forever)
        self.fake_claude()
        return await self.lead()

    async def test_lead_stop_releases_call(self):
        chat, lead = await self.hang()
        call = asyncio.create_task(self.call(lead, *(task(f"п{i}") for i in range(5))))
        await self.until(lambda: sum(w.busy for w in FakeWorker.made if w.sid != lead) == 4)
        await self.mgr.stop(chat.sid)
        async with asyncio.timeout(5):
            results = (await call)["results"]
        self.assertEqual({r["status"] for r in results}, {"stopped"})
        self.assertEqual(len(FakeWorker.made), 5)  # пятое поручение так и не запускалось

    async def test_node_stop_releases_call(self):
        _, lead = await self.hang()
        call = asyncio.create_task(self.call(lead, task("раз")))
        await self.until(lambda: any(w.busy and w.sid != lead for w in FakeWorker.made))
        sid = next(iter(self.mgr.team.active))
        await self.mgr.agents.stop(lead, sid)
        async with asyncio.timeout(5):
            self.assertEqual((await call)["results"][0]["status"], "stopped")
        self.assertNotIn(sid, self.mgr.workers)
        with self.assertRaisesRegex(ValueError, "уже завершён"):
            await self.mgr.agents.stop(lead, sid)

    async def test_slow_task_is_returned_by_wait_and_reports_are_limited(self):
        gate = asyncio.Event()

        async def long_report(worker, text):
            await gate.wait()
            worker._add({"kind": "text", "id": worker.new_id(), "text": "я" * 10_000})
            worker.result()

        FakeWorker.script = staticmethod(long_report)
        self.fake_claude()
        _, lead = await self.lead()
        with patch("app.team.WAIT", .05):
            results = (await self.call(lead, *(task(f"п{i}") for i in range(8))))["results"]
        self.assertEqual([r["status"] for r in results], ["running"] * 4 + ["pending"] * 4)
        self.assertIn("wait", results[0]["report"])
        gate.set()
        data = await self.call(lead, action="wait")
        self.assertEqual({r["status"] for r in data["results"]}, {"completed"})
        self.assertLess(len(json.dumps(data, ensure_ascii=False)), 30_000)
        self.assertTrue(all("обрезано" in r["report"] and len(r["report"]) < 3100 for r in data["results"]))
        self.assertGreater(len(self.node(data["results"][0])["summary"]), 7900)  # в узле отчёт полнее
        self.assertEqual((await self.call(lead, action="wait"))["results"], [])

    async def test_permission_is_answered_in_lead_chat(self):
        async def asking(worker, text):
            future = worker.perms["t1"] = asyncio.get_running_loop().create_future()
            worker._add({"kind": "permission", "id": "perm:t1", "token": "t1", "tool": "Bash", "input": {},
                         "tool_use_id": "call", "title": None, "state": "pending"})
            worker._patch("perm:t1", state="allowed" if await future == "allow" else "denied")
            await answer(worker, text)

        FakeWorker.script = staticmethod(asking)
        self.fake_claude()
        chat, lead = await self.lead()
        call = asyncio.create_task(self.call(lead, task("раз")))

        def shown():
            return next((i for i in chat.items if i["kind"] == "permission"), None)

        await self.until(shown)
        item = shown()
        sid = next(iter(self.mgr.team.active))
        self.assertEqual((item["agent_id"], item["tool_use_id"], item["title"]), (sid, None, "Исполнитель 1: Bash"))
        self.assertEqual(self.mgr.agents.get(lead, sid)["status"], "waiting")
        self.assertFalse(self.mgr.resolve(chat.sid, "чужой", "allow", None, None))
        self.assertTrue(self.mgr.resolve(chat.sid, "t1", "allow", None, None))
        self.assertEqual((await call)["results"][0]["status"], "completed")
        self.assertEqual(shown()["state"], "allowed")

    async def test_workers_are_hidden_from_lists(self):
        _, lead = await self.hang()
        call = asyncio.create_task(self.call(lead, task("раз")))
        await self.until(lambda: any(w.busy and w.sid != lead for w in FakeWorker.made))
        sid = next(iter(self.mgr.team.active))
        data = self.mgr.codex.get(sid)
        data["items"] = [{"kind": "user", "id": "u", "text": "поручение"}]  # непустая сессия видна в списках
        self.mgr.codex.save(data)
        self.assertNotIn(sid, self.mgr.running())
        self.assertNotIn(sid, {a["sid"] for a in self.mgr.activity.snapshot()["agents"]})
        with patch.dict(os.environ, {"DATA_DIR": str(self.root / "main-data")}):
            from app import main
        claude = SimpleNamespace(session_id=sid, cwd=str(self.folder))
        with patch.object(main, "mgr", self.mgr), patch.object(main, "cfg", self.cfg), \
                patch.object(main.sessinfo, "list_sessions", return_value=[claude]), \
                patch.object(main, "_job_links", return_value={}), \
                patch.object(main.scenarios, "session_links", return_value={}):
            listed = {s["id"] for s in await main.sessions()}
        self.assertIn("chat", listed)
        self.assertNotIn(sid, listed)
        self.assertEqual(self.mgr.session_folders(sid), self.mgr.session_folders("chat"))
        await self.mgr.stop("chat")
        await call

    async def test_executor_survives_restart(self):
        self.fake_claude()
        chat, lead = await self.lead()
        first = (await self.call(lead, task("раз")))["results"][0]
        await self.shutdown()
        FakeWorker.release = asyncio.Event()
        self.mgr = Manager(self.cfg)
        self.assertTrue(self.mgr.team.is_worker(first["id"]))
        self.assertEqual([i["kind"] for i in self.mgr.agents.items_of(lead, first["id"])], ["tool", "text"])
        await self.mgr.send("chat", "дальше", None)
        await self.until(lambda: (w := self.mgr.workers.get(lead)) is not None and w.busy)
        again = (await self.call(lead, task("раз", "исправь", worker="w1")))["results"][0]
        self.assertEqual((again["id"], again["status"]), (first["id"], "completed"))
        self.assertEqual(self.worker_of(first["id"]).texts, ["исправь"])
        self.assertEqual([i["kind"] for i in self.mgr.agents.items_of(lead, first["id"])],
                         ["tool", "text", "user", "tool", "text"])

    async def test_native_pair_keeps_builtin_subagents(self):
        connections = []

        class CLI(FakeCLI):
            def __init__(self, options=None):
                super().__init__(options)
                connections.append(options)

        with patch.object(sdk, "ClaudeSDKClient", CLI):
            chat = self.mgr.conversations.create("chat", str(self.folder), "claude")
            await self.mgr.set_prefs(chat.sid, None, None, lead=CLAUDE)
            await self.mgr.send(chat.sid, "привет", None)
            await self.until(lambda: connections and not chat.busy)
        options = connections[-1]
        self.assertIn(orchestrator.WORKER, options.agents)
        self.assertNotIn(team.SERVER, options.mcp_servers)
        self.assertIn("webapp_delegation", options.mcp_servers)
        worker = self.mgr.workers[chat.data["agents"]["claude"]["sid"]]
        worker.busy = True
        with self.assertRaisesRegex(ValueError, "только в режиме оркестратора"):
            await self.call(worker.sid, task("раз"))
        worker.busy = False


class BridgeTests(unittest.TestCase):
    def test_tools_and_call_model(self):
        self.assertEqual([t["name"] for t in team_mcp.TOOLS], ["assign", "wait"])
        self.assertEqual(team_mcp.handle({"method": "tools/list"}), {"tools": team_mcp.TOOLS})
        body = team.Call(sid="s", action="assign", tasks=[task("x" * 200)])
        self.assertEqual(len(body.tasks[0].title), 120)
        for bad in (task("a", extra=1), task("a", "x" * 40_001)):
            with self.assertRaises(ValueError):
                team.Call(sid="s", action="assign", tasks=[bad])


if __name__ == "__main__":
    unittest.main()
