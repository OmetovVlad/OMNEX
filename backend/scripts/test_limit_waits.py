"""Автопродолжение после лимита подписки: разбор ошибок CLI, ожидание сброса и отмена."""
import asyncio
import json
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import claude_agent_sdk as sdk
from app.codex_app import CodexAppWorker
from app.config import Config
from app.conversations import Conversations
from app.limit_waits import (GIVE_UP_NOTE, MANUAL_NOTE, MARGIN, OVERDUE_NOTE, RESUME_NOTE, RESUME_PROMPT, RETRY_DELAYS,
                             LimitWaits, claude_limit, codex_limit, find_limit, parse_reset)
from app.runner import Conn, Manager

TOMSK = ZoneInfo("Asia/Tomsk")
NOW = datetime(2026, 12, 21, 18, 31, tzinfo=TOMSK).timestamp()
FIVE_HOURS = "You've hit your 5-hour limit · resets 10:10pm (Asia/Tomsk)"
CODEX = ("You’ve hit your usage limit. Upgrade to Pro (https://chatgpt.com/explore/pro), visit "
         "https://chatgpt.com/settings/usage to purchase more credits or try again at ")


def tomsk(*args) -> float:
    return datetime(*args, tzinfo=TOMSK).timestamp()


class ParseTests(unittest.TestCase):
    """Тексты взяты из настоящих чатов."""

    def test_claude_reset_times(self):
        for text, expected in (
                (FIVE_HOURS, tomsk(2026, 12, 21, 22, 10)),
                ("You've hit your 5-hour limit · resets 12am (Asia/Tomsk)", tomsk(2026, 12, 22, 0, 0)),
                ("You've hit your weekly limit · resets 9am (Asia/Tomsk)", tomsk(2026, 12, 22, 9, 0)),
                ("You've hit your weekly limit · resets Dec 28, 9am (Asia/Tomsk)", tomsk(2026, 12, 28, 9, 0)),
                ("You've hit your weekly limit · resets Jan 3, 9am (Asia/Tomsk)", tomsk(2027, 1, 3, 9, 0)),
                ("You've hit your session limit · resets 12:20pm (Asia/Tomsk)", tomsk(2026, 12, 22, 12, 20))):
            with self.subTest(text):
                self.assertEqual(parse_reset(text, NOW), expected)

    def test_reset_that_has_just_passed_is_not_tomorrow(self):
        self.assertEqual(parse_reset("resets 6:20pm (Asia/Tomsk)", NOW), tomsk(2026, 12, 21, 18, 20))

    def test_codex_uses_time_of_this_pc(self):
        now = datetime(2026, 12, 10, 1, 0).timestamp()
        self.assertEqual(parse_reset(CODEX + "1:08 AM.", now), datetime(2026, 12, 10, 1, 8).timestamp())
        self.assertEqual(parse_reset(CODEX + "Dec 12th, 2026 2:45 PM.", now), datetime(2026, 12, 12, 14, 45).timestamp())

    def test_exact_window_wins_over_rounded_text(self):
        at = tomsk(2026, 12, 21, 22, 10) + 37
        windows = {"five_hour": {"utilization": 1, "resetsAt": at, "status": "rejected"},
                   "seven_day_opus": {"utilization": 1, "resetsAt": NOW + 5 * 86400, "status": "rejected"}}
        self.assertEqual(find_limit(FIVE_HOURS, windows, NOW), {"until": at, "window": "five_hour"})

    def test_message_without_time_uses_windows(self):
        text = "You've hit your usage limit. Try again later."
        self.assertIsNone(codex_limit(text, None, "x"))
        windows = {"primary": {"utilization": 1, "resetsAt": time.time() + 900}, "secondary": {"utilization": .4, "resetsAt": time.time() + 9000}}
        self.assertEqual(codex_limit(text, windows, "x"), {"until": windows["primary"]["resetsAt"], "window": "primary",
                                                           "engine": "codex", "account": "x"})

    def test_other_errors_are_not_awaited(self):
        for error, text in (("rate_limit", "Fable 5 requires usage credits. Switch to another model to continue."),
                            ("rate_limit", "API Error: Server is temporarily limiting requests (not your usage limit)"),
                            ("invalid_request", "Prompt is too long"),
                            ("authentication_failed", "Failed to authenticate: this login reached its time limit")):
            with self.subTest(text):
                self.assertIsNone(claude_limit(error, text, None, "c"))


class LimitedCLI:
    """Claude Code, который отвечает ошибкой лимита, пока лимит не восстановлен."""
    limited = True
    received = []

    def __init__(self, options=None):
        self.out = asyncio.Queue()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        pass

    async def set_permission_mode(self, mode):
        pass

    async def interrupt(self):
        pass

    async def query(self, prompt):
        LimitedCLI.received.append(prompt)
        limited = LimitedCLI.limited
        if limited:
            at = int(time.time()) + 3600
            text = time.strftime("You've hit your 5-hour limit · resets %I:%M%p", time.localtime(at))
            await self.out.put(sdk.RateLimitEvent(uuid="u", session_id="s", rate_limit_info=sdk.RateLimitInfo(
                status="rejected", raw={"status": "rejected", "unifiedWindows": {
                    "five_hour": {"utilization": 1, "resetsAt": at, "status": "rejected"}}})))
        else:
            text = "Готово"
        await self.out.put(sdk.AssistantMessage(content=[sdk.TextBlock(text)], model="fake",
                                                error="rate_limit" if limited else None))
        await self.out.put(sdk.ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=limited,
                                             num_turns=1, session_id="s"))

    async def receive_messages(self):
        while True:
            yield await self.out.get()


class LimitWaitTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = root = Path(self.temp.name)
        cfg = SimpleNamespace(data_dir=root, project_roots=(str(root),), model=None, permission_mode="default",
                              cli_path=None, idle_timeout=60)
        cfg.path_allowed = lambda path: Config.path_allowed(cfg, path)
        self.patches = [patch("app.runner.sdk.ClaudeSDKClient", LimitedCLI),
                        patch("app.runtime.claude.cli_binary", return_value="claude"),
                        patch("app.runner.sessinfo.get_session_info", return_value=None),
                        patch("app.chat_titles.suggest", new=AsyncMock(return_value=None)),
                        patch("app.accounts.Accounts.prepare")]
        for p in self.patches:
            p.start()
        LimitedCLI.limited, LimitedCLI.received = True, []
        self.mgr = Manager(cfg)
        self.waits = self.mgr.limit_waits
        self.conn = Conn()
        self.mgr.connect(self.conn)
        self.chat = self.mgr.conversations.create("chat", str(root), "claude")

    async def asyncTearDown(self):
        await self.mgr.shutdown()
        for p in reversed(self.patches):
            p.stop()
        self.temp.cleanup()

    async def settle(self, sid="chat"):
        async with asyncio.timeout(3):
            while True:
                await asyncio.sleep(.01)
                worker = self.mgr.workers.get(sid)
                if sid not in self.mgr.running() and (worker is None or worker.queue.empty()):
                    return

    async def ask(self, text="Собери отчёт", sid="chat", **kw):
        await self.mgr.send(sid, text, str(self.root), **kw)
        await self.settle(sid)

    def restore(self):
        """Наступило время сброса, лимит снова есть."""
        LimitedCLI.limited = False
        for limits in self.mgr.limits_by.values():
            for window in limits["windows"].values():
                window.update(resetsAt=time.time() - 1)
        for wait in self.waits.items.values():
            wait["until"] = time.time() - 1

    def notes(self):
        return [i["text"] for i in self.chat.items if i["kind"] == "note"]

    async def test_chat_waits_and_continues_after_reset(self):
        await self.ask()
        wait = self.waits.items["chat"]
        self.assertEqual((wait["engine"], wait["window"]), ("claude", "five_hour"))
        self.assertAlmostEqual(wait["until"], time.time() + 3600 + MARGIN, delta=5)
        sent = [self.conn.queue.get_nowait() for _ in range(self.conn.queue.qsize())]
        self.assertEqual([m["wait"] for m in sent if m["type"] == "limit_wait"], [wait])
        await self.waits.tick()
        self.assertEqual(len(LimitedCLI.received), 1)  # ещё рано

        self.restore()
        await self.waits.tick()
        await self.settle()
        self.assertEqual(LimitedCLI.received[1], RESUME_PROMPT)  # прошлый ход уже есть в сессии Claude
        self.assertEqual(self.notes(), [RESUME_NOTE])
        self.assertEqual(self.chat.items[-2]["text"], "Готово")
        self.assertEqual(sum(i["kind"] == "user" for i in self.chat.items), 1)
        self.assertEqual((self.waits.items, self.waits.fruitless), ({}, {}))
        await self.waits.tick()
        self.assertEqual(len(LimitedCLI.received), 2)

    async def test_message_from_another_profile_cancels_the_wait(self):
        await self.ask()
        other = self.mgr.accounts.create("claude", "Второй")
        with patch.object(self.mgr.accounts, "require_ready"):
            self.mgr.set_session_account("chat", "claude", other.id)
        self.assertIn("chat", self.waits.items)  # переключить профиль — ещё не продолжить
        LimitedCLI.limited = False
        await self.ask("Продолжи")
        self.assertEqual(self.waits.items, {})
        self.restore()
        await self.waits.tick()
        self.assertEqual(len(LimitedCLI.received), 2)
        self.assertEqual(json.loads(self.waits.path.read_text("utf-8")), {})

    async def test_message_to_another_agent_cancels_the_wait(self):
        await self.ask()
        self.chat.select("api")
        await self.ask("Продолжи", engine="api")  # провайдера нет: ход не удался, но пользователь уже решил сам
        self.assertEqual(self.waits.items, {})

    async def test_stop_cancels_the_wait(self):
        await self.ask()
        await self.mgr.stop("chat")
        self.assertEqual(self.waits.items, {})

    async def test_compact_neither_starts_nor_cancels_the_wait(self):
        await self.ask("/compact")
        self.assertEqual(self.waits.items, {})
        await self.ask()
        wait = self.waits.items["chat"]
        await self.ask("/compact")
        self.assertIs(self.waits.items["chat"], wait)

    async def test_wait_survives_server_restart(self):
        await self.ask()
        restored = LimitWaits(self.mgr)
        self.assertEqual(restored.items, self.waits.items)

    async def test_long_overdue_wait_only_leaves_a_note(self):
        await self.ask()
        self.waits.items["chat"]["until"] = time.time() - 3 * 86400
        await self.waits.tick()
        self.assertEqual((self.notes(), len(LimitedCLI.received), self.waits.items), ([OVERDUE_NOTE], 1, {}))
        self.assertEqual(Conversations(self.mgr).get("chat").items[-1]["text"], OVERDUE_NOTE)

    async def test_selected_profile_without_limit_postpones(self):
        await self.ask()
        later = time.time() + 7200
        account = self.mgr.account_for("chat", "claude").id
        self.mgr.limits_by[account] = {"windows": {
            "seven_day": {"utilization": 1, "resetsAt": later, "status": "rejected"},
            "seven_day_opus": {"utilization": 1, "resetsAt": later + 9000, "status": "rejected"}}}
        self.waits.items["chat"]["until"] = time.time() - 1
        await self.waits.tick()
        self.assertEqual(self.waits.items["chat"]["until"], later + MARGIN)
        self.assertEqual(len(LimitedCLI.received), 1)

    async def test_early_reset_wakes_the_chat(self):
        await self.ask()
        account = self.waits.items["chat"]["account"]
        self.mgr.update_limits(account, {"status": "allowed", "unifiedWindows": {
            "five_hour": {"utilization": .99, "resetsAt": time.time() + 3600, "status": "allowed"}}})
        self.assertGreater(self.waits.items["chat"]["until"], time.time())  # запоздавший замер — ещё не сброс
        LimitedCLI.limited = False
        self.mgr.limits_cleared(account, ["five_hour"], None)
        await self.waits.tick()
        await self.settle()
        self.assertEqual(self.notes(), [RESUME_NOTE])

    async def test_repeated_limit_backs_off_and_gives_up(self):
        await self.ask()
        for n, delay in enumerate(RETRY_DELAYS[1:], 1):
            self.mgr.limits_by.clear()
            self.waits.items["chat"]["until"] = time.time() - 1
            with patch("app.limit_waits.find_limit", return_value={"until": time.time() - 60, "window": None}):
                await self.waits.tick()
                await self.settle()
            self.assertAlmostEqual(self.waits.items["chat"]["until"], time.time() + delay, delta=5)
            self.assertEqual(len(LimitedCLI.received), n + 1)
        self.mgr.limits_by.clear()
        self.waits.items["chat"]["until"] = time.time() - 1
        await self.waits.tick()
        await self.settle()
        self.assertEqual((self.waits.items, self.notes()[-1]), ({}, GIVE_UP_NOTE))

    async def test_manual_resume_uses_selected_agent(self):
        await self.ask()
        LimitedCLI.limited = False
        await self.waits.resume("chat", self.chat.engine, MANUAL_NOTE)
        await self.settle()
        self.assertEqual((self.notes(), self.waits.items), ([MANUAL_NOTE], {}))
        with self.assertRaisesRegex(ValueError, "уже продолжили"):
            await self.waits.resume("chat")

    async def test_other_agent_receives_history_on_manual_resume(self):
        await self.ask()
        self.chat.select("codex")
        with patch.object(self.mgr, "send", AsyncMock(side_effect=RuntimeError("нет Codex"))) as send, \
                self.assertLogs("app.conversations", "ERROR"):
            await self.waits.resume("chat", "codex", MANUAL_NOTE)
            await self.settle()
        prompt = send.call_args.args[1]
        self.assertIn("Собери отчёт", prompt)
        self.assertTrue(prompt.endswith(RESUME_PROMPT))

    async def test_queued_message_after_limit_is_answered_first(self):
        await self.mgr.send("chat", "Первое", None)
        await self.mgr.send("chat", "Второе", None)
        await self.settle()
        self.assertEqual(len(LimitedCLI.received), 2)
        self.assertEqual(list(self.waits.items), ["chat"])

    async def test_session_outside_shared_chats_continues_too(self):
        await self.ask(sid="native")
        self.assertIn("native", self.waits.items)
        self.restore()
        await self.waits.tick()
        await self.settle("native")
        self.assertEqual(LimitedCLI.received[-1], RESUME_PROMPT)
        self.assertEqual(self.waits.items, {})

    async def test_jobs_and_scenarios_are_skipped(self):
        self.waits.skip = lambda sid: sid == "native"
        await self.ask(sid="native")
        self.assertEqual(self.waits.items, {})

    async def test_codex_error_is_marked(self):
        worker = CodexAppWorker.__new__(CodexAppWorker)
        added = []
        worker._add, worker.account, worker.rate_limits = added.append, SimpleNamespace(id="x"), None
        at = time.localtime(time.time() + 1800)
        message = CODEX + time.strftime("%I:%M %p.", at)
        worker._turn_result({"status": "failed", "error": {"message": message}})
        worker._turn_result({"status": "failed", "error": {"message": "stream disconnected"}})
        self.assertEqual(added[0]["text"], f"Codex: {message}")
        self.assertEqual((added[0]["limit"]["engine"], added[0]["limit"]["account"]), ("codex", "x"))
        self.assertAlmostEqual(added[0]["limit"]["until"], time.time() + 1800, delta=61)
        self.assertNotIn("limit", added[1])


if __name__ == "__main__":
    unittest.main()
