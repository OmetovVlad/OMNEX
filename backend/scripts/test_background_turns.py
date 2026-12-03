"""Регрессия: ход, который CLI начинает сам после фоновой задачи, не должен блокировать сессию.

17.11 Claude запустил `sleep 120` в фоне и закончил ход. Через две минуты CLI сам начал
новый ход, но WebApp между ходами не читал поток SDK. Буфер заполнился, CLI встал на stdout,
следующее сообщение с фото встало на stdin, и «Стоп» тоже не проходил.

Поддельный CLI ниже повторяет ограниченные каналы: stdout (вместе с буфером SDK) вмещает
несколько сообщений, stdin — одно; пока CLI пишет в полный stdout, stdin он не читает.
"""
import asyncio
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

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
            yield await self.out.get()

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


class BackgroundTurnTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        cfg = SimpleNamespace(data_dir=root, project_roots=(str(root),), model=None, permission_mode="default",
                              cli_path=None, idle_timeout=30.0)
        cfg.path_allowed = lambda path: Config.path_allowed(cfg, path)
        self.patches = [patch("app.runner.cli_binary", return_value="claude"),
                        patch("app.runner.sessinfo.get_session_info", return_value=None),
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


if __name__ == "__main__":
    unittest.main()
