"""Автоматические названия чатов: без сети и без запуска CLI (модель подменяется)."""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="chat-titles-test-data-"))

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import chat_titles, main
from app.config import Config
from app.conversations import Conversations
from app.providers import ApiError, complete_text
from app.runner import Conn, Manager


class TitleTextTests(unittest.TestCase):
    def test_fallback_title(self):
        self.assertEqual(chat_titles.fallback_title("  Привет,\n  мир!  "), "Привет, мир!")
        self.assertEqual(chat_titles.fallback_title(""), "Новый чат")
        self.assertEqual(chat_titles.fallback_title("", attachments=True), "Вложения")
        self.assertEqual(len(chat_titles.fallback_title("а" * 300)), 100)

    def test_clean_title(self):
        self.assertEqual(chat_titles.clean_title("«Отчёт за декабрь»"), "Отчёт за декабрь")
        self.assertEqual(chat_titles.clean_title("Название: Исправление бага.\nПояснение"), "Исправление бага")
        self.assertEqual(chat_titles.clean_title('"Title: Fix login"'), "Fix login")
        self.assertIsNone(chat_titles.clean_title("Новый чат"))
        self.assertIsNone(chat_titles.clean_title("   \n  "))
        self.assertIsNone(chat_titles.clean_title("`Название:`"))
        self.assertEqual(len(chat_titles.clean_title("слово " * 60)), chat_titles.MAX_TITLE)

    def test_prompt_has_context(self):
        prompt = chat_titles.build_prompt("Проверь\nлоги", attachments=True, folder="/projects/alpha")
        self.assertIn("Проверь логи", prompt)
        self.assertIn("alpha", prompt)
        self.assertIn("файлы", prompt)
        self.assertIn("я" * chat_titles.SNIPPET, chat_titles.build_prompt("я" * 5000))
        self.assertNotIn("я" * (chat_titles.SNIPPET + 1), chat_titles.build_prompt("я" * 5000))

    def test_pick_model_prefers_light(self):
        models = [
            {"value": "deepseek/deepseek-r1", "displayName": "DeepSeek R1"},
            {"value": "claude-opus", "displayName": "Opus"},
            {"value": "google/gemini-flash", "displayName": "Gemini Flash"},
            {"value": "openai/gpt-4o-mini", "displayName": "GPT-4o mini"},
        ]
        self.assertEqual(chat_titles.pick_model(models), "google/gemini-flash")
        self.assertEqual(chat_titles.pick_model([{"value": "default"}, {"value": "vendor/one"}]), "vendor/one")
        self.assertIsNone(chat_titles.pick_model([]))

    def test_rank_models_word_tokens_and_aliases(self):
        # «mini» внутри «gemini» — не повод считать модель лёгкой; кривые алиасы провайдера — позже.
        self.assertEqual(chat_titles.pick_model([
            {"value": "google/gemini-2.5-pro", "displayName": "Gemini Pro"},
            {"value": "openai/gpt-4o-mini", "displayName": "GPT-4o mini"},
        ]), "openai/gpt-4o-mini")
        ranked = chat_titles.rank_models([
            {"value": "anthropic/mistralai/mistral-5-flash[1m]", "displayName": "Mistral 5 Flash"},
            {"value": "deepseek/deepseek-v4.1-flash-1214", "displayName": "DeepSeek Flash"},
            {"value": "deepseek/deepseek-r1", "displayName": "DeepSeek R1"},
        ])
        self.assertEqual(ranked[0], "deepseek/deepseek-v4.1-flash-1214")
        self.assertEqual(ranked[-1], "deepseek/deepseek-r1")


class CompleteTextTests(unittest.TestCase):
    def test_complete_text_retries_other_protocol(self):
        calls = []

        def fake_stream(protocol, base_url, token, model, system, messages, images, turn_start, tools,
                        cancel, emit, calls_list, max_tokens=None, timeout=None):
            calls.append(protocol)
            if protocol == "anthropic":
                raise ApiError(404, '{"error": "endpoint not supported for this model"}')
            return {"text": "  Готово  "}

        with patch("app.providers.stream_step", side_effect=fake_stream):
            text = complete_text("anthropic", "https://example.test", "token", "claude-haiku", "sys", "prompt",
                                 max_tokens=64, timeout=5)
        self.assertEqual(text, "  Готово  ")
        self.assertEqual(calls, ["anthropic", "openai"])


class ApiTitleTests(unittest.IsolatedAsyncioTestCase):
    async def test_unknown_model_falls_back_to_next(self):
        account = SimpleNamespace(name="Провайдер", base_url="https://example.test", token="token",
                                  models=({"value": "anthropic/vendor/flash[1m]", "displayName": "Vendor Flash"},
                                          {"value": "vendor/big", "displayName": "Big"}),
                                  manual_model_ids=())
        calls = []

        def fake_complete(protocol, base_url, token, model, system, prompt, *, max_tokens, timeout):
            calls.append(model)
            if len(calls) == 1:
                raise ApiError(400, '{"error": {"message": "anthropic/vendor/flash[1m] is not a valid model ID"}}')
            return "Сводка продаж"

        with patch("app.chat_titles.complete_text", side_effect=fake_complete):
            text = await chat_titles._api_title(account, "prompt", 10)
        self.assertEqual(text, "Сводка продаж")
        self.assertEqual(calls, ["anthropic/vendor/flash[1m]", "vendor/big"])

        calls.clear()
        with patch("app.chat_titles.complete_text", side_effect=ApiError(401, '{"error": "bad key"}')) as complete:
            with self.assertRaises(ApiError):
                await chat_titles._api_title(account, "prompt", 10)
        complete.assert_called_once()


class FakeWorker:
    def __init__(self, mgr, sid, *args, **kwargs):
        self.mgr, self.sid = mgr, sid
        self.busy, self.closing = False, False
        self.model, self.context, self.client = "test-model", None, None
        self.queue = asyncio.Queue()
        self.items = []
        self.task = asyncio.create_task(self.main())

    def state(self):
        return {"running": self.busy, "queued": 0, "model": self.model, "context": None, "started": None}

    def snapshot(self):
        return {"type": "snapshot", "sid": self.sid, "items": [], "state": self.state(), "prefs": {}}

    def event(self, ev):
        self.mgr.publish(self.sid, {"type": "event", "sid": self.sid, "seq": 1, "ev": ev})

    def send(self, text, images):
        self.queue.put_nowait((text, images))

    async def main(self):
        try:
            while True:
                text, images = await self.queue.get()
                self.busy = True
                self.event({"op": "state", **self.state()})
                try:
                    self.event({"op": "add", "item": {"kind": "text", "id": "reply", "text": "ok"}})
                    self.event({"op": "add", "item": {"kind": "result", "id": "result", "is_error": False}})
                finally:
                    self.busy = False
                    self.event({"op": "state", **self.state()})
        finally:
            self.closing = True
            self.mgr.worker_done(self)

    async def stop(self):
        pass

    async def apply_prefs(self, *args, **kwargs):
        pass

    def compact(self):
        pass


class ConversationTitleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.cfg = cfg = SimpleNamespace(data_dir=root, project_roots=(str(root),), model=None,
                                         permission_mode="default", cli_path=None)
        cfg.path_allowed = lambda path: Config.path_allowed(cfg, path)
        self.patches = [patch("app.runner.Worker", FakeWorker),
                        patch("app.runner.CodexWorker", FakeWorker),
                        patch("app.runner.make_codex_worker", FakeWorker),
                        patch("app.runner.ApiWorker", FakeWorker),
                        patch("app.runner.sessinfo.get_session_info", return_value=None)]
        for p in self.patches:
            p.start()
        self.mgr = Manager(cfg)
        self.chat = self.mgr.conversations.create("shared", str(root), "claude")
        self.conn = Conn()
        self.mgr.connect(self.conn)

    async def asyncTearDown(self):
        await self.mgr.shutdown()
        for p in reversed(self.patches):
            p.stop()

    async def finish(self, chat=None):
        chat = chat or self.chat
        await asyncio.wait_for(chat.task, 2)
        if chat.title_task is not None:
            await asyncio.wait_for(chat.title_task, 2)

    async def test_generated_title_replaces_fallback(self):
        suggest = AsyncMock(return_value="Отчёт за декабрь")
        with patch("app.chat_titles.suggest", suggest):
            await self.mgr.send("shared", "Сделай отчёт за декабрь по продажам", None, engine="claude")
            self.assertEqual(self.chat.data["title"], "Сделай отчёт за декабрь по продажам")
            self.assertFalse(self.chat.data["titleAuto"])
            await self.finish()
        self.assertEqual(self.chat.data["title"], "Отчёт за декабрь")
        args = suggest.call_args.args
        self.assertEqual(args[3], "Сделай отчёт за декабрь по продажам")
        self.assertEqual(suggest.call_args.kwargs["attachments"], False)
        restored = Conversations(self.mgr).get("shared")
        self.assertEqual(restored.data["title"], "Отчёт за декабрь")

    async def test_failed_generation_keeps_text_title(self):
        with patch("app.chat_titles.suggest", AsyncMock(return_value=None)):
            await self.mgr.send("shared", "Проверь   логи\nсервера", None, engine="claude")
            await self.finish()
        self.assertEqual(self.chat.data["title"], "Проверь логи сервера")
        self.assertFalse(self.chat.data["titleAuto"])

    async def test_manual_rename_is_not_overwritten(self):
        release = asyncio.Event()

        async def slow(*args, **kwargs):
            await release.wait()
            return "Позднее название"

        with patch("app.chat_titles.suggest", side_effect=slow):
            await self.mgr.send("shared", "Исходный текст", None, engine="claude")
            with patch.object(main, "mgr", self.mgr), patch.object(main, "cfg", self.cfg):
                await main.rename("shared", main.Rename(title="Моё имя"))
            release.set()
            await self.finish()
        self.assertEqual(self.chat.data["title"], "Моё имя")

    async def test_slash_command_is_not_a_title(self):
        with patch("app.chat_titles.suggest", AsyncMock(return_value=None)) as suggest:
            await self.mgr.send("shared", "/compact", None, engine="claude")
            await self.finish()
            self.assertEqual(self.chat.data["title"], chat_titles.DEFAULT_TITLE)
            self.assertTrue(self.chat.data["titleAuto"])
            self.assertIsNone(self.chat.title_task)
            await self.mgr.send("shared", "Сделай сводку", None, engine="claude")
            await self.finish()
            self.assertEqual(self.chat.data["title"], "Сделай сводку")
            self.assertEqual(suggest.call_count, 1)

    async def test_attachments_fallback_and_prompt_flag(self):
        images = [{"media_type": "image/png", "data": "aGVsbG8="}]
        suggest = AsyncMock(return_value="Скриншот ошибки")
        with patch("app.chat_titles.suggest", suggest):
            await self.mgr.send("shared", "", None, images, engine="claude")
            self.assertEqual(self.chat.data["title"], "Вложения")
            await self.finish()
        self.assertEqual(self.chat.data["title"], "Скриншот ошибки")
        self.assertEqual(suggest.call_args.args[3], "")
        self.assertTrue(suggest.call_args.kwargs["attachments"])

    async def test_task_chat_keeps_its_name(self):
        chat = self.mgr.conversations.create("job-chat", str(self.temp.name), "api")
        chat.data["title"] = "API сводка"
        chat.data["titleAuto"] = False
        chat.save()
        with patch("app.chat_titles.suggest", AsyncMock(return_value="Другое")) as suggest:
            await self.mgr.send("job-chat", "Проверь логи", None, engine="api")
            await self.finish(chat)
        self.assertEqual(chat.data["title"], "API сводка")
        suggest.assert_not_awaited()

    def test_legacy_chat_auto_flag(self):
        from app.conversations import Conversation
        data = {"cwd": self.temp.name, "folder": None, "projectId": None, "engine": "claude",
                "created": 1, "updated": 1, "title": "Новый чат",
                "accounts": {"claude": None, "codex": None, "api": None}, "profile": None,
                "items": [], "agents": {}}
        legacy = Conversation(self.mgr.conversations, {**data, "id": "legacy-auto"})
        self.assertTrue(legacy.data["titleAuto"])
        named = Conversation(self.mgr.conversations, {**data, "id": "legacy-named", "title": "Ручное имя"})
        self.assertFalse(named.data["titleAuto"])


if __name__ == "__main__":
    unittest.main()
