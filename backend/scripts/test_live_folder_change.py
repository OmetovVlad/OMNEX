"""Фаза 2: смена папки и проекта у чата с сообщениями.

Проверяются: остановка воркеров и пересоздание в новой папке, Codex — тот же тред
(`exec resume <thread> -C <новая папка>`), API — новый cwd, Claude — новая нативная сессия
в новой папке с переносом истории механизмом общего чата, блокировка во время хода,
смена проекта и растяжка папок проекта.
"""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="live-folder-data-"))

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient
from app import codex as codex_mod
from app import main
from app.config import Config, norm_path
from app.runner import Conn, Manager


class FakeWorker:
    """Фейковый воркер для всех движков: запоминает вызовы и умеет закрываться отменой задачи."""

    instances: list = []
    calls: list = []
    gate = None
    closed: list = []

    def __init__(self, mgr, sid, *args, **kwargs):
        self.mgr, self.sid = mgr, sid
        self.args, self.kwargs = args, kwargs
        first = args[0] if args else None
        self.cwd = first if isinstance(first, str) else (first or {}).get("cwd") if isinstance(first, dict) else None
        self.busy, self.closing = False, False
        self.model, self.context, self.client = None, None, None
        self.queue: asyncio.Queue = asyncio.Queue()
        self.items: list = []
        self.started = False
        FakeWorker.instances.append(self)
        self.task = asyncio.create_task(self.main())

    def state(self):
        return {"running": self.busy, "queued": self.queue.qsize(), "model": self.model, "context": None, "started": None}

    def snapshot(self):
        return {"type": "snapshot", "sid": self.sid, "cwd": self.cwd, "items": [], "state": self.state(), "prefs": {}}

    def event(self, ev):
        self.mgr.publish(self.sid, {"type": "event", "sid": self.sid, "seq": 1, "ev": ev})

    def send(self, text, images, **kwargs):
        FakeWorker.calls.append((self.sid, text, list(images or [])))
        self.started = True
        self.queue.put_nowait((text, images))

    def resolve(self, token, *args):
        return False

    async def apply_prefs(self, *args, **kwargs):
        pass

    def compact(self):
        self.send("/compact", [])

    async def stop(self):
        if FakeWorker.gate:
            FakeWorker.gate.set()

    async def main(self):
        try:
            while True:
                text, images = await self.queue.get()
                self.busy = True
                self.event({"op": "state", **self.state()})
                try:
                    if FakeWorker.gate:
                        await FakeWorker.gate.wait()
                    self.event({"op": "add", "item": {"kind": "text", "id": "reply", "text": "готово", "streaming": True}})
                    self.event({"op": "patch", "id": "reply", "set": {"streaming": False}})
                    self.event({"op": "add", "item": {"kind": "result", "id": "result", "is_error": False}})
                finally:
                    self.busy = False
                    self.event({"op": "state", **self.state()})
        finally:
            self.closing = True
            FakeWorker.closed.append(self.sid)
            self.mgr.worker_done(self)


class LiveBase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.projects_root = self.root / "Projects"
        self.data_dir = self.root / "data"
        self.a, self.b, self.c = (self.projects_root / name for name in ("alpha", "beta", "gamma"))
        for folder in (self.a, self.b, self.c, self.data_dir):
            folder.mkdir(parents=True, exist_ok=True)
        self.cfg = SimpleNamespace(data_dir=self.data_dir, project_roots=(str(self.projects_root),),
                                   model=None, permission_mode="default")
        self.cfg.path_allowed = lambda path: Config.path_allowed(self.cfg, path)
        self.mgr = Manager(self.cfg)
        self.patchers = [patch.object(main, "mgr", self.mgr), patch.object(main, "cfg", self.cfg)]
        for patcher in self.patchers:
            patcher.start()
        self.addCleanup(lambda: [p.stop() for p in reversed(self.patchers)])
        main.app.dependency_overrides[main.require_auth] = lambda: None
        self.addCleanup(lambda: main.app.dependency_overrides.clear())
        self.client = TestClient(main.app)
        self.project = self.mgr.projects.create("Alpha", [str(self.a), str(self.b)])
        self.other = self.mgr.projects.create("Gamma", [str(self.c)])

    def message(self, chat, text="сообщение"):
        chat.items.append({"kind": "user", "id": f"u:{len(chat.items)}", "text": text, "images": 0, "engine": chat.engine})


class LiveFolderHttpTests(LiveBase):
    def test_claude_gets_new_native_session_and_keeps_history(self):
        sid = self.client.post("/api/sessions", json={"engine": "claude", "projectId": self.project["id"]}).json()["id"]
        chat = self.mgr.conversations.get(sid)
        self.message(chat, "старый вопрос")
        old_child = chat.data["agents"]["claude"]["sid"]
        self.mgr.prefs.set(old_child, model="opus", mode="acceptEdits", effort="high")
        response = self.client.patch(f"/api/sessions/{sid}/folder", json={"cwd": str(self.b)})
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data["folder"], str(self.b))
        self.assertEqual(data["projectId"], self.project["id"])
        new_child = chat.data["agents"]["claude"]["sid"]
        self.assertNotEqual(new_child, old_child, "Claude должен начать новую нативную сессию")
        # История перейдёт в новую сессию целиком: курсор и увиденные сообщения сброшены.
        self.assertEqual(chat.data["agents"]["claude"]["cursor"], 0)
        self.assertEqual(chat.data["agents"]["claude"]["seen_users"], [])
        self.assertNotIn(old_child, self.mgr.conversations.owners)
        self.assertIs(self.mgr.conversations.owners[new_child], chat)
        # Настройки модели и режима перенесены на новую сессию.
        self.assertEqual(self.mgr.prefs.get(new_child), {"model": "opus", "mode": "acceptEdits", "effort": "high"})
        # Исходная лента чата осталась на месте.
        self.assertTrue(any(item.get("text") == "старый вопрос" for item in chat.items))

    def test_codex_keeps_thread_and_session_in_new_folder(self):
        sid = self.client.post("/api/sessions", json={"engine": "codex"}).json()["id"]
        chat = self.mgr.conversations.get(sid)
        self.message(chat, "вопрос")
        child = chat.data["agents"]["codex"]["sid"]
        stored = self.mgr.codex.get(child)
        stored["thread"] = "thread-42"
        self.mgr.codex.save(stored)
        response = self.client.patch(f"/api/sessions/{sid}/folder", json={"projectId": self.project["id"], "cwd": str(self.b)})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["folder"], str(self.b))
        self.assertEqual(chat.data["agents"]["codex"]["sid"], child, "Codex продолжает тот же тред")
        after = self.mgr.codex.get(child)
        self.assertEqual(after["cwd"], str(self.b))
        self.assertEqual(after["thread"], "thread-42")

    def test_api_agent_keeps_history_and_updates_cwd(self):
        sid = self.client.post("/api/sessions", json={"engine": "api"}).json()["id"]
        chat = self.mgr.conversations.get(sid)
        self.message(chat, "вопрос")
        child = chat.data["agents"]["api"]["sid"]
        stored = self.mgr.api.get(child)
        stored["messages"] = [{"role": "user", "content": "вопрос"}]
        self.mgr.api.save(stored)
        response = self.client.patch(f"/api/sessions/{sid}/folder", json={"cwd": str(self.a)})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(chat.data["agents"]["api"]["sid"], child)
        after = self.mgr.api.get(child)
        self.assertEqual(after["cwd"], str(self.a))
        self.assertEqual(after["messages"], [{"role": "user", "content": "вопрос"}])
        self.assertEqual(after["id"], child)

    def test_move_to_no_folder_runs_in_chats_workspace(self):
        sid = self.client.post("/api/sessions", json={"engine": "claude", "projectId": self.project["id"]}).json()["id"]
        chat = self.mgr.conversations.get(sid)
        self.message(chat)
        response = self.client.patch(f"/api/sessions/{sid}/folder", json={"projectId": None, "cwd": None})
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertIsNone(data["folder"])
        self.assertIsNone(data["projectId"])
        self.assertEqual(data["cwd"], str(self.data_dir / "chats" / sid))

    def test_project_switch_uses_primary_folder_and_project_folders(self):
        sid = self.client.post("/api/sessions", json={"engine": "claude", "projectId": self.other["id"]}).json()["id"]
        chat = self.mgr.conversations.get(sid)
        self.message(chat)
        response = self.client.patch(f"/api/sessions/{sid}/folder", json={"projectId": self.project["id"]})
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data["projectId"], self.project["id"])
        self.assertEqual(data["folder"], str(self.a))
        self.assertEqual(set(self.mgr.session_folders(sid)), {str(self.a), str(self.b)})
        self.assertEqual(set(self.mgr.session_skill_folders(sid)), {str(self.a), str(self.b)})

    def test_leftover_project_only_updates_project_without_new_session(self):
        sid = self.client.post("/api/sessions", json={"engine": "claude", "projectId": self.project["id"]}).json()["id"]
        chat = self.mgr.conversations.get(sid)
        self.message(chat)
        child = chat.data["agents"]["claude"]["sid"]
        # Папка та же, проект снимаем — воркеры и нативная сессия не перезапускаются.
        response = self.client.patch(f"/api/sessions/{sid}/folder", json={"projectId": None, "cwd": str(self.a)})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIsNone(response.json()["projectId"])
        self.assertEqual(chat.data["agents"]["claude"]["sid"], child)

    def test_busy_chat_cannot_change_folder(self):
        sid = self.client.post("/api/sessions", json={"engine": "claude", "projectId": self.project["id"]}).json()["id"]
        chat = self.mgr.conversations.get(sid)
        self.message(chat)
        chat.busy = True
        try:
            response = self.client.patch(f"/api/sessions/{sid}/folder", json={"cwd": str(self.b)})
        finally:
            chat.busy = False
        self.assertEqual(response.status_code, 400)
        self.assertIn("Дождитесь окончания ответа", response.json()["detail"])
        self.assertEqual(chat.data["cwd"], str(self.a))

    def test_queued_chat_cannot_change_folder(self):
        sid = self.client.post("/api/sessions", json={"engine": "claude"}).json()["id"]
        chat = self.mgr.conversations.get(sid)
        self.message(chat)
        chat.queue.put_nowait(("child", "claude", "x", [], 0, []))
        response = self.client.patch(f"/api/sessions/{sid}/folder", json={"cwd": str(self.a)})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(chat.data["folder"], None)

    def test_invalid_folder_rejected_for_non_empty_chat(self):
        sid = self.client.post("/api/sessions", json={"engine": "claude", "projectId": self.project["id"]}).json()["id"]
        chat = self.mgr.conversations.get(sid)
        self.message(chat)
        # Папка не из проекта.
        self.assertEqual(self.client.patch(f"/api/sessions/{sid}/folder", json={"cwd": str(self.c)}).status_code, 400)
        # Служебная папка OMNEX.
        self.assertEqual(self.client.patch(f"/api/sessions/{sid}/folder", json={"cwd": str(self.data_dir / "chats")}).status_code, 400)
        self.assertEqual(chat.data["folder"], str(self.a))
        self.assertEqual(chat.data["projectId"], self.project["id"])

    def test_empty_chat_still_uses_synchronous_path(self):
        sid = self.client.post("/api/sessions", json={"engine": "claude"}).json()["id"]
        chat = self.mgr.conversations.get(sid)
        old_child = chat.data["agents"]["claude"]["sid"]
        response = self.client.patch(f"/api/sessions/{sid}/folder", json={"cwd": str(self.a)})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["folder"], str(self.a))
        self.assertEqual(chat.data["agents"]["claude"]["sid"], old_child, "Пустой чат не пересоздаёт нативную сессию")

    def test_native_session_without_conversation_still_404(self):
        response = self.client.patch("/api/sessions/native-test/folder", json={"cwd": str(self.a)})
        self.assertEqual(response.status_code, 404)


class LiveFolderTurnTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.projects_root = root / "Projects"
        self.data_dir = root / "data"
        self.a, self.b, self.c = (self.projects_root / name for name in ("alpha", "beta", "gamma"))
        for folder in (self.a, self.b, self.c, self.data_dir):
            folder.mkdir(parents=True, exist_ok=True)
        self.cfg = SimpleNamespace(data_dir=self.data_dir, project_roots=(str(self.projects_root),),
                                   model=None, permission_mode="default")
        self.cfg.path_allowed = lambda path: Config.path_allowed(self.cfg, path)
        FakeWorker.instances, FakeWorker.calls, FakeWorker.closed, FakeWorker.gate = [], [], [], None
        self.patches = [
            patch("app.runner.Worker", FakeWorker),
            patch("app.runner.CodexWorker", FakeWorker),
            patch("app.runner.make_codex_worker", FakeWorker),
            patch("app.runner.ApiWorker", FakeWorker),
            patch("app.chat_titles.suggest", new=AsyncMock(return_value=None)),
            patch("app.runner.sessinfo.get_session_info", return_value=None),
            patch.object(main, "cfg", self.cfg),
        ]
        for p in self.patches:
            p.start()
        self.mgr = Manager(self.cfg)
        self.main_patch = patch.object(main, "mgr", self.mgr)
        self.main_patch.start()
        self.project = self.mgr.projects.create("Alpha", [str(self.a), str(self.b)])
        self.conn = Conn()
        self.mgr.connect(self.conn)

    async def asyncTearDown(self):
        await self.mgr.shutdown()
        self.main_patch.stop()
        for p in reversed(self.patches):
            p.stop()
        self.temp.cleanup()

    async def finish(self, chat):
        await asyncio.wait_for(chat.task, 2)

    def calls_for(self, sid):
        return [call for call in FakeWorker.calls if call[0] == sid]

    async def move(self, sid, **body):
        return await main.session_folder(sid, main.SessionFolder(**body))

    async def test_claude_turn_after_move_starts_new_session_with_history(self):
        chat = self.mgr.conversations.create("c1", str(self.a), "claude", project_id=self.project["id"])
        await self.mgr.subscribe(self.conn, "c1")
        while not self.conn.queue.empty():
            self.conn.queue.get_nowait()
        await self.mgr.send("c1", "первый вопрос", None, engine="claude")
        await self.finish(chat)
        old_child = chat.data["agents"]["claude"]["sid"]
        old_worker = self.mgr.workers.get(old_child)
        self.assertIsNotNone(old_worker)
        self.assertEqual(self.calls_for(old_child)[0][1], "первый вопрос")

        snapshot = await self.move("c1", cwd=str(self.b))
        self.assertEqual(snapshot["folder"], str(self.b))
        # Старый воркер остановлен и убран, новая нативная сессия в новой папке.
        self.assertTrue(old_worker.task.done())
        self.assertNotIn(old_child, self.mgr.workers)
        new_child = chat.data["agents"]["claude"]["sid"]
        self.assertNotEqual(new_child, old_child)
        self.assertNotIn(old_child, self.mgr.conversations.owners)
        self.assertIs(self.mgr.conversations.owners[new_child], chat)
        # Подписчики получили снимок с новой папкой.
        messages = []
        while not self.conn.queue.empty():
            messages.append(self.conn.queue.get_nowait())
        self.assertTrue(any(m.get("type") == "snapshot" and m.get("folder") == str(self.b) for m in messages))
        self.assertTrue(any(m.get("type") == "sessions_changed" for m in messages))

        await self.mgr.send("c1", "второй вопрос", None, engine="claude")
        await self.finish(chat)
        new_worker = self.mgr.workers.get(new_child)
        self.assertIsNotNone(new_worker)
        self.assertEqual(new_worker.cwd, str(self.b), "новый воркер запущен в новой папке")
        self.assertTrue(new_worker.kwargs.get("new"), "Claude начинает новую нативную сессию")
        prompt = self.calls_for(new_child)[0][1]
        self.assertIn("<conversation_history>", prompt)
        self.assertIn("первый вопрос", prompt)
        self.assertIn("второй вопрос", prompt)
        self.assertEqual(len(self.calls_for(old_child)), 1, "старая нативная сессия больше не используется")

    async def test_codex_turn_after_move_resumes_thread_in_new_folder(self):
        chat = self.mgr.conversations.create("c2", str(self.a), "codex", project_id=self.project["id"])
        child = chat.data["agents"]["codex"]["sid"]
        stored = self.mgr.codex.get(child)
        stored["thread"] = "thread-7"
        self.mgr.codex.save(stored)
        await self.mgr.send("c2", "первый", None, engine="codex")
        await self.finish(chat)
        old_worker = FakeWorker.instances[-1]
        self.assertEqual(old_worker.cwd, str(self.a))

        snapshot = await self.move("c2", cwd=str(self.b))
        self.assertEqual(snapshot["folder"], str(self.b))
        self.assertTrue(old_worker.task.done())
        self.assertNotIn(child, self.mgr.workers)
        self.assertEqual(chat.data["agents"]["codex"]["sid"], child, "тот же дочерний чат и тред")
        self.assertEqual(self.mgr.codex.get(child)["cwd"], str(self.b))
        self.assertEqual(self.mgr.codex.get(child)["thread"], "thread-7")

        await self.mgr.send("c2", "второй", None, engine="codex")
        await self.finish(chat)
        new_worker = self.mgr.workers.get(child)
        self.assertIsNotNone(new_worker)
        self.assertEqual(new_worker.cwd, str(self.b), "Codex пересоздан в новой папке")
        self.assertEqual(new_worker.args[0]["thread"], "thread-7")
        self.assertEqual(self.calls_for(child)[-1][1], "второй", "история не пересылается заново — тред продолжается")

    async def test_api_turn_after_move_uses_new_folder(self):
        chat = self.mgr.conversations.create("c3", str(self.a), "api", project_id=self.project["id"])
        child = chat.data["agents"]["api"]["sid"]
        await self.mgr.send("c3", "первый", None, engine="api")
        await self.finish(chat)
        old_worker = FakeWorker.instances[-1]
        snapshot = await self.move("c3", cwd=str(self.b))
        self.assertEqual(snapshot["folder"], str(self.b))
        self.assertTrue(old_worker.task.done())
        self.assertEqual(chat.data["agents"]["api"]["sid"], child)
        self.assertEqual(self.mgr.api.get(child)["cwd"], str(self.b))
        await self.mgr.send("c3", "второй", None, engine="api")
        await self.finish(chat)
        new_worker = self.mgr.workers.get(child)
        self.assertEqual(new_worker.cwd, str(self.b))
        self.assertEqual(self.calls_for(child)[-1][1], "второй")

    async def test_both_engines_are_moved_together(self):
        chat = self.mgr.conversations.create("c4", str(self.a), "claude", project_id=self.project["id"])
        await self.mgr.send("c4", "вопрос claude", None, engine="claude")
        await self.finish(chat)
        claude_old = chat.data["agents"]["claude"]["sid"]
        chat.select("codex")
        await self.mgr.send("c4", "вопрос codex", None, engine="codex")
        await self.finish(chat)
        codex_child = chat.data["agents"]["codex"]["sid"]
        self.assertNotEqual(claude_old, codex_child)
        workers_before = {sid: self.mgr.workers.get(sid) for sid in (claude_old, codex_child)}
        self.assertTrue(all(workers_before.values()))

        await self.move("c4", cwd=str(self.b))
        claude_new = chat.data["agents"]["claude"]["sid"]
        self.assertNotEqual(claude_new, claude_old)
        self.assertEqual(chat.data["agents"]["codex"]["sid"], codex_child)
        self.assertTrue(all(worker.task.done() for worker in workers_before.values()))
        self.assertEqual(self.mgr.codex.get(codex_child)["cwd"], str(self.b))
        # У обоих агентов сброс только у Claude; у Codex тред продолжается без повторной истории.
        self.assertEqual(chat.data["agents"]["claude"]["cursor"], 0)
        self.assertNotEqual(chat.data["agents"]["codex"].get("cursor", 0), 0)

        await self.mgr.send("c4", "вопрос после переезда", None, engine="claude")
        await self.finish(chat)
        prompt = self.calls_for(claude_new)[0][1]
        self.assertIn("вопрос claude", prompt)
        self.assertIn("вопрос codex", prompt)
        self.assertIn("вопрос после переезда", prompt)

    async def test_move_waits_for_idle_turn(self):
        chat = self.mgr.conversations.create("c5", str(self.a), "claude", project_id=self.project["id"])
        FakeWorker.gate = asyncio.Event()
        await self.mgr.send("c5", "долгий вопрос", None, engine="claude")
        await asyncio.sleep(0.02)
        self.assertTrue(chat.busy)
        with self.assertRaisesRegex(ValueError, "Дождитесь окончания ответа"):
            await chat.move(str(self.b), self.project["id"])
        child = chat.data["agents"]["claude"]["sid"]
        self.assertEqual(self.mgr.workers.get(child).cwd, str(self.a))
        FakeWorker.gate.set()
        await self.finish(chat)
        FakeWorker.gate = None
        snapshot = await self.move("c5", cwd=str(self.b))
        self.assertEqual(snapshot["folder"], str(self.b))
        self.assertNotEqual(chat.data["agents"]["claude"]["sid"], child)

    async def test_second_move_recreates_session_again(self):
        chat = self.mgr.conversations.create("c6", str(self.a), "claude", project_id=self.project["id"])
        await self.mgr.send("c6", "раз", None, engine="claude")
        await self.finish(chat)
        first = chat.data["agents"]["claude"]["sid"]
        await self.move("c6", cwd=str(self.b))
        second = chat.data["agents"]["claude"]["sid"]
        self.assertNotEqual(first, second)
        await self.move("c6", cwd=str(self.a))
        third = chat.data["agents"]["claude"]["sid"]
        self.assertNotEqual(second, third)
        self.assertNotIn(first, self.mgr.conversations.owners)
        self.assertNotIn(second, self.mgr.conversations.owners)
        self.assertIs(self.mgr.conversations.owners[third], chat)
        await self.mgr.send("c6", "два", None, engine="claude")
        await self.finish(chat)
        # В новую сессию переходит вся история, включая ответы на сообщения в старых папках.
        prompt = self.calls_for(third)[0][1]
        self.assertIn("раз", prompt)
        self.assertIn("два", prompt)


class CodexResumeArgsTests(unittest.TestCase):
    def test_resume_uses_new_folder(self):
        with tempfile.TemporaryDirectory() as dirname:
            root = Path(dirname)
            folder = root / "new"
            folder.mkdir()
            (root / "home").mkdir()
            worker = codex_mod.CodexWorker.__new__(codex_mod.CodexWorker)
            worker.cwd = str(folder)
            worker.sid = "codex-child"
            worker.data = {"thread": "thread-99"}
            worker.account = SimpleNamespace(home=root / "home", command=lambda *a: ["codex"])
            worker.mgr = SimpleNamespace(
                prefs=SimpleNamespace(get=lambda _: {"mode": "default", "model": "default", "effort": "medium"}),
                session_folders=lambda sid: (str(folder),),
            )
            with patch("app.codex.webapp_mcp_args", return_value=[]), patch("app.codex.addons.codex_mcp", return_value=([], {})):
                args = worker._args([])
            self.assertEqual(args[args.index("-C") + 1], str(folder))
            self.assertIn("resume", args)
            self.assertEqual(args[args.index("resume") + 1], "thread-99")


if __name__ == "__main__":
    unittest.main()
