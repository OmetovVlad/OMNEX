"""Регрессия: ход, который CLI начинает сам после фоновой задачи, не должен блокировать сессию.

17.11 Claude запустил `sleep 120` в фоне и закончил ход. Через две минуты CLI сам начал
новый ход, но WebApp между ходами не читал поток SDK. Буфер заполнился, CLI встал на stdout,
следующее сообщение с фото встало на stdin, и «Стоп» тоже не проходил.

Поддельный CLI ниже повторяет ограниченные каналы: stdout (вместе с буфером SDK) вмещает
несколько сообщений, stdin — одно; пока CLI пишет в полный stdout, stdin он не читает.
"""
import asyncio
import os
import sys
import time
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import claude_agent_sdk as sdk
from app.config import Config
from app.runner import Conn, Manager

OUT_CAPACITY = 5    # буфер SDK + канал stdout
STDIN_CAPACITY = 1  # канал stdin
EVENTS_PER_TURN = 12


class FakeCLI:
    instances = []

    def __init__(self, options=None):
        self.out = asyncio.Queue(maxsize=OUT_CAPACITY)
        self.stdin = asyncio.Queue(maxsize=STDIN_CAPACITY)
        self.wakeups = asyncio.Queue()
        self.received = []
        self.interrupts = 0
        FakeCLI.instances.append(self)

    async def __aenter__(self):
        self.task = asyncio.create_task(self.main())
        return self

    async def __aexit__(self, *exc):
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)

    async def query(self, prompt):
        if isinstance(prompt, str):
            text, chunks = prompt, 1
        else:
            messages = [m async for m in prompt]
            content = messages[0]["message"]["content"]
            text = next(b["text"] for b in content if b["type"] == "text")
            chunks = 1 + sum(1 for b in content if b["type"] == "image") * 3  # фото не влезает в канал
        for n in range(chunks):
            await self.stdin.put((text, n == chunks - 1))

    async def receive_messages(self):
        while True:
            msg = await self.out.get()
            if msg is EXIT:  # процесс CLI завершился сам
                return
            yield msg

    async def receive_response(self):  # старый способ чтения: только до result
        async for msg in self.receive_messages():
            yield msg
            if isinstance(msg, sdk.ResultMessage):
                return

    async def interrupt(self):
        self.interrupts += 1

    async def set_permission_mode(self, mode):
        pass

    async def main(self):
        while True:
            stdin = asyncio.ensure_future(self.stdin.get())
            wake = asyncio.ensure_future(self.wakeups.get())
            done, pending = await asyncio.wait({stdin, wake}, return_when=asyncio.FIRST_COMPLETED)
            for f in pending:
                f.cancel()
            if wake in done:
                if stdin in done:  # не терять уже прочитанное
                    self.stdin._queue.appendleft(stdin.result())
                await self.turn("Скриншоты из ChatGPT готовы")
                continue
            text, last = stdin.result()
            if not last:
                continue
            self.received.append(text)
            await self.turn(f"Ответ: {text}")
            if text == "фоновая задача":
                asyncio.get_running_loop().call_later(0.05, self.wakeups.put_nowait, "task-notification")

    async def turn(self, text):
        msg_id = uuid.uuid4().hex
        await self.out.put(sdk.StreamEvent(uuid=msg_id, session_id="s", event={
            "type": "message_start", "message": {"id": msg_id}}))
        await self.out.put(sdk.StreamEvent(uuid=msg_id, session_id="s", event={
            "type": "content_block_start", "index": 0, "content_block": {"type": "text"}}))
        for _ in range(EVENTS_PER_TURN):
            await self.out.put(sdk.StreamEvent(uuid=msg_id, session_id="s", event={
                "type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "."}}))
        await self.out.put(sdk.AssistantMessage(content=[sdk.TextBlock(text)], model="fake"))
        await self.out.put(sdk.ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1,
                                             is_error=False, num_turns=1, session_id="s"))


PHOTO = [{"media_type": "image/jpeg", "data": "QUJD"}]
EXIT = object()


class BackgroundTurnTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        cfg = SimpleNamespace(data_dir=root, project_roots=(str(root),), model=None, permission_mode="default",
                              cli_path=None, idle_timeout=30.0)
        cfg.path_allowed = lambda path: Config.path_allowed(cfg, path)
        self.patches = [patch("app.runtime.claude.cli_binary", return_value="claude"),
                        patch("app.runner.sessinfo.get_session_info", return_value=None),
                        patch("app.chat_titles.suggest", new=AsyncMock(return_value=None)),
                        patch.object(sdk, "ClaudeSDKClient", FakeCLI)]
        for p in self.patches:
            p.start()
        FakeCLI.instances = []
        self.mgr = Manager(cfg)
        self.conn = Conn()
        self.mgr.connect(self.conn)
        self.root = root

    async def asyncTearDown(self):
        await self.mgr.shutdown()
        for p in reversed(self.patches):
            p.stop()
        self.temp.cleanup()

    async def until(self, cond, timeout=3):
        async def wait():
            while not cond():
                await asyncio.sleep(0.01)
        await asyncio.wait_for(wait(), timeout)

    def texts(self, items):
        return [i["text"] for i in items if i["kind"] == "text"]

    async def test_cli_update_releases_idle_worker_and_honors_stop_while_waiting(self):
        chat = self.mgr.conversations.create("paused", str(self.root), "claude")
        await self.mgr.send("paused", "первое", None)
        await self.until(lambda: not chat.busy)
        async with self.mgr.pause_cli("claude"):
            self.assertFalse(self.mgr.workers)
            await self.mgr.send("paused", "отменённое", None)
            await self.until(lambda: chat.waiting_for_cli is not None)
            await self.mgr.stop("paused")
            await self.until(lambda: not chat.busy)
            self.assertTrue(chat.items[-1]["cancelled"])
            await self.mgr.send("paused", "новое", None)
            await self.until(lambda: chat.waiting_for_cli is not None)
            self.assertFalse(self.mgr.workers)
        await self.until(lambda: not chat.busy)
        self.assertEqual([instance.received for instance in FakeCLI.instances], [["первое"], ["новое"]])

    async def test_cancel_queued_while_waiting_for_cli_update(self):
        chat = self.mgr.conversations.create("paused-cancel", str(self.root), "claude")
        await self.mgr.send("paused-cancel", "первое", None)
        await self.until(lambda: not chat.busy)
        async with self.mgr.pause_cli("claude"):
            await self.mgr.send("paused-cancel", "отменённое", None)
            await self.until(lambda: chat.waiting_entry is not None)
            item = next(i for i in chat.items if i.get("text") == "отменённое")
            self.assertTrue(item["queued"])
            self.assertEqual(chat.state()["queued"], 1)
            self.assertTrue(self.mgr.cancel_queued("paused-cancel", item["id"]))
            self.assertTrue(item["cancelled"])
            self.assertFalse(item["queued"])
            self.assertEqual(chat.state()["queued"], 0)
            await self.until(lambda: not chat.busy)
            await self.mgr.send("paused-cancel", "второе", None)
            await self.until(lambda: chat.waiting_entry is not None)
            second = next(i for i in chat.items if i.get("text") == "второе")
            # «Отправить сразу» для сообщения, ждущего обновления CLI, просто перезапускает ожидание
            self.assertTrue(await self.mgr.send_queued_now("paused-cancel", second["id"]))
        await self.until(lambda: not chat.busy)
        self.assertEqual([instance.received for instance in FakeCLI.instances], [["первое"], ["второе"]])

    async def test_native_session_survives_turn_started_by_cli(self):
        sid = str(uuid.uuid4())
        await self.mgr.send(sid, "фоновая задача", str(self.root))
        worker = self.mgr.workers[sid]
        await self.until(lambda: "Скриншоты из ChatGPT готовы" in self.texts(worker.items) and not worker.busy)

        # Вывод самостоятельного хода виден в чате и завершён result.
        self.assertEqual([i["kind"] for i in worker.items].count("result"), 2)

        # Сообщение с фото после такого хода доходит до CLI и получает свой ответ.
        await self.mgr.send(sid, "посмотри фото", str(self.root), PHOTO)
        await self.until(lambda: "Ответ: посмотри фото" in self.texts(worker.items) and not worker.busy)
        self.assertEqual(FakeCLI.instances[0].received, ["фоновая задача", "посмотри фото"])

    async def test_stop_interrupts_turn_started_by_cli(self):
        sid = str(uuid.uuid4())
        await self.mgr.send(sid, "фоновая задача", str(self.root))
        worker = self.mgr.workers[sid]
        await self.until(lambda: FakeCLI.instances and FakeCLI.instances[0].received and not worker.busy)
        cli = FakeCLI.instances[0]
        gate = asyncio.Event()
        original = cli.turn

        async def slow_turn(text):
            if text.startswith("Скриншоты"):
                await cli.out.put(sdk.AssistantMessage(content=[sdk.TextBlock("…")], model="fake"))
                await gate.wait()
            await original(text)
        cli.turn = slow_turn
        await self.until(lambda: worker.busy)
        await asyncio.wait_for(self.mgr.stop(sid), 1)
        self.assertEqual(cli.interrupts, 1)
        gate.set()
        await self.until(lambda: not worker.busy)

    async def test_shared_chat_shows_turn_started_by_agent(self):
        chat = self.mgr.conversations.create("shared", str(self.root), "claude")
        await self.mgr.subscribe(self.conn, "shared")
        await self.mgr.send("shared", "фоновая задача", None)
        await self.until(lambda: "Скриншоты из ChatGPT готовы" in self.texts(chat.items) and not chat.busy)
        follow = [i for i in chat.items if i.get("text") == "Скриншоты из ChatGPT готовы"][0]
        self.assertEqual(follow["engine"], "claude")
        self.assertEqual(chat.data["agents"]["claude"]["cursor"], len(chat.items))

        await self.mgr.send("shared", "посмотри фото", None, PHOTO)
        await self.until(lambda: "Ответ: посмотри фото" in self.texts(chat.items) and not chat.busy)
        statuses = [m for m in self.conn.queue._queue if m.get("type") == "status" and m.get("sid") == "shared"]
        self.assertEqual([m["running"] for m in statuses], [True, False, True, False, True, False])

    def background_agent(self, sid, status="running"):
        return self.mgr.agents.upsert(sid, "toolu_design", engine="claude", kind="agent", background=True,
                                      status=status, description="Дизайн: этап 1", agent_id="ada556")

    async def test_idle_timeout_keeps_cli_while_background_agent_works(self):
        """15.12, ProjectLeonida: ход кончился, два фоновых субагента работали, а простой
        без сообщений закрыл CLI — и субагенты умерли вместе с процессом."""
        self.mgr.cfg.idle_timeout = 0.05
        sid = str(uuid.uuid4())
        await self.mgr.send(sid, "запусти дизайнера", str(self.root))
        worker = self.mgr.workers[sid]
        await self.until(lambda: FakeCLI.instances and FakeCLI.instances[0].received and not worker.busy)
        self.background_agent(sid)
        await asyncio.sleep(0.4)  # восемь таймаутов простоя
        self.assertIs(self.mgr.workers.get(sid), worker)
        self.assertEqual(self.mgr.agents.get(sid, "toolu_design")["status"], "running")
        # Обновление и перезапуск сервера тоже ждут фоновую работу, а не только ход.
        self.assertEqual(self.mgr.running(), set())
        self.assertEqual(self.mgr.background(), {sid})

        self.background_agent(sid, status="completed")
        await self.until(lambda: sid not in self.mgr.workers)
        self.assertEqual(len(FakeCLI.instances), 1)

    async def test_shared_chat_reports_background_work(self):
        chat = self.mgr.conversations.create("shared-bg", str(self.root), "claude")
        await self.mgr.send("shared-bg", "запусти дизайнера", None)
        await self.until(lambda: FakeCLI.instances and FakeCLI.instances[0].received and not chat.busy)
        child = chat.ensure_agent("claude")
        self.background_agent(child)
        self.assertEqual(self.mgr.background(), {child, "shared-bg"})
        # Список чатов отмечает «Ждёт субагента» по активности: ход закончен, субагент работает.
        agent = next(a for a in self.mgr.activity.snapshot()["agents"] if a["sid"] == "shared-bg")
        self.assertFalse(agent["running"])
        self.assertEqual([(s["kind"], s["status"]) for s in agent["subagents"]], [("agent", "running")])

    async def test_idle_timeout_closes_cli_without_background_work(self):
        self.mgr.cfg.idle_timeout = 0.05
        sid = str(uuid.uuid4())
        await self.mgr.send(sid, "привет", str(self.root))
        await self.until(lambda: sid not in self.mgr.workers)

    async def test_cli_exit_during_background_work_restarts_and_resumes(self):
        sid = str(uuid.uuid4())
        await self.mgr.send(sid, "запусти дизайнера", str(self.root))
        worker = self.mgr.workers[sid]
        await self.until(lambda: FakeCLI.instances and FakeCLI.instances[0].received and not worker.busy)
        self.background_agent(sid)

        FakeCLI.instances[0].out.put_nowait(EXIT)
        await self.until(lambda: len(FakeCLI.instances) == 2 and FakeCLI.instances[1].received and not worker.busy)
        self.assertIs(self.mgr.workers.get(sid), worker)
        prompt = FakeCLI.instances[1].received[0]
        self.assertIn("неожиданно завершился", prompt)
        self.assertIn("«Дизайн: этап 1» (agentId ada556)", prompt)
        self.assertEqual(self.mgr.agents.get(sid, "toolu_design")["status"], "stopped")
        notes = [i for i in worker.items if i["kind"] == "note"]
        self.assertEqual(len(notes), 1)
        self.assertNotIn(prompt, [i.get("text") for i in worker.items if i["kind"] == "user"])

    async def test_cli_exit_without_background_work_just_closes(self):
        sid = str(uuid.uuid4())
        await self.mgr.send(sid, "привет", str(self.root))
        worker = self.mgr.workers[sid]
        await self.until(lambda: FakeCLI.instances and FakeCLI.instances[0].received and not worker.busy)
        FakeCLI.instances[0].out.put_nowait(EXIT)
        await self.until(lambda: sid not in self.mgr.workers)
        self.assertEqual(len(FakeCLI.instances), 1)

    async def test_cli_that_keeps_exiting_is_not_restarted_forever(self):
        sid = str(uuid.uuid4())
        await self.mgr.send(sid, "запусти дизайнера", str(self.root))
        worker = self.mgr.workers[sid]
        for n in range(4):
            await self.until(lambda: len(FakeCLI.instances) == n + 1 and FakeCLI.instances[n].received
                             and not worker.busy)
            self.background_agent(sid)
            FakeCLI.instances[n].out.put_nowait(EXIT)
        await self.until(lambda: sid not in self.mgr.workers)
        self.assertEqual(len(FakeCLI.instances), 4)
        self.assertIn("несколько раз подряд", worker.items[-1]["text"])

    async def test_server_restart_resumes_interrupted_background_work(self):
        """Перезапуск сервера тоже убивает процессы CLI: при старте агент получает поручение
        продолжить фоновую работу, оборванную вместе с ними."""
        sid = str(uuid.uuid4())
        old_sid = str(uuid.uuid4())
        self.background_agent(sid)
        self.mgr.agents.upsert(sid, "toolu_done", engine="claude", kind="agent", background=True,
                               status="completed", description="Уже готово")
        self.mgr.agents.upsert(sid, "toolu_sync", engine="claude", kind="agent", background=False,
                               status="running", description="Синхронный")
        self.mgr.agents.upsert(old_sid, "toolu_old", engine="claude", kind="agent", background=True,
                               status="running", description="Давняя работа")
        self.mgr.agents.flush()
        old_file = self.mgr.agents._path(old_sid)
        os.utime(old_file, (time.time() - 7 * 3600,) * 2)

        restarted = Manager(self.mgr.cfg)  # новый процесс сервера с тем же каталогом данных
        info = SimpleNamespace(cwd=str(self.root))
        with patch("app.runner.sessinfo.get_session_info", return_value=info), \
                patch.object(Manager, "_load_full", staticmethod(lambda _sid: ([], info, None))):
            self.assertEqual(await restarted.resume_interrupted(), [sid])
        try:
            worker = restarted.workers[sid]
            await self.until(lambda: FakeCLI.instances and FakeCLI.instances[0].received and not worker.busy)
            prompt = FakeCLI.instances[0].received[0]
            self.assertIn("Сервер WebApp перезапускался", prompt)
            self.assertIn("«Дизайн: этап 1» (agentId ada556)", prompt)
            self.assertNotIn("Уже готово", prompt)
            self.assertNotIn("Синхронный", prompt)
            self.assertEqual([i["kind"] for i in worker.items][:1], ["note"])
            self.assertEqual(restarted.agents.get(sid, "toolu_design")["status"], "stopped")
            self.assertNotIn(old_sid, restarted.workers)
        finally:
            await restarted.shutdown()


if __name__ == "__main__":
    unittest.main()
