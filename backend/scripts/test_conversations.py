"""Offline end-to-end queue and session routing regressions with fake agents."""
import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.runner import Manager, Conn
from app.conversations import RESUME_NOTE, RESUME_PROMPT, Conversations
from app.config import Config


class FakeWorker:
    calls = []
    stops = []
    gate = None
    running_count = 0
    max_running = 0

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
        self.event({"op": "add", "item": {"kind": "user", "id": "native-user", "text": text}})
        self.queue.put_nowait((text, images))

    async def main(self):
        try:
            while True:
                text, images = await self.queue.get()
                self.busy = True
                FakeWorker.running_count += 1
                FakeWorker.max_running = max(FakeWorker.max_running, FakeWorker.running_count)
                FakeWorker.calls.append((self.sid, text, images))
                self.event({"op": "state", **self.state()})
                try:
                    if FakeWorker.gate:
                        await FakeWorker.gate.wait()
                    self.event({"op": "add", "item": {"kind": "thinking", "id": "private", "text": "PRIVATE"}})
                    self.event({"op": "add", "item": {"kind": "tool", "id": "tool", "name": "Shell",
                        "input": {"command": "test"}, "result": {"text": "tests passed", "is_error": False}}})
                    self.event({"op": "add", "item": {"kind": "text", "id": "reply", "text": "reply", "streaming": True}})
                    self.event({"op": "delta", "id": "reply", "text": " completed"})
                    self.event({"op": "patch", "id": "reply", "set": {"streaming": False}})
                    self.event({"op": "add", "item": {"kind": "result", "id": "result", "is_error": False}})
                finally:
                    FakeWorker.running_count -= 1
                    self.busy = False
                    self.event({"op": "state", **self.state()})
        finally:
            self.closing = True
            self.mgr.worker_done(self)

    async def stop(self):
        FakeWorker.stops.append(self.sid)
        if FakeWorker.gate:
            FakeWorker.gate.set()

    def resolve(self, token, *args):
        return token == "permission-token"

    async def apply_prefs(self, *args, **kwargs):
        pass

    def compact(self):
        self.send("/compact", [])


class ConversationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.cfg = cfg = SimpleNamespace(data_dir=root, project_roots=(str(root),), model=None, permission_mode="default")
        cfg.path_allowed = lambda path: Config.path_allowed(cfg, path)
        self.patches = [patch("app.runner.Worker", FakeWorker), patch("app.runner.CodexWorker", FakeWorker),
                        patch("app.runner.make_codex_worker", FakeWorker),
                        patch("app.chat_titles.suggest", new=AsyncMock(return_value=None)),
                        patch("app.runner.sessinfo.get_session_info", return_value=None)]
        for p in self.patches:
            p.start()
        FakeWorker.calls, FakeWorker.stops, FakeWorker.gate = [], [], None
        FakeWorker.running_count, FakeWorker.max_running = 0, 0
        self.mgr = Manager(cfg)
        self.conn = Conn()
        self.mgr.connect(self.conn)
        self.chat = self.mgr.conversations.create("shared", str(root), "claude")
        await self.mgr.subscribe(self.conn, "shared")

    async def asyncTearDown(self):
        await self.mgr.shutdown()
        for p in reversed(self.patches):
            p.stop()
        self.temp.cleanup()

    async def finish(self):
        await asyncio.wait_for(self.chat.task, 2)

    async def test_sessions_without_folders_run_and_reload_for_both_agents(self):
        workspaces = []
        for engine in ("claude", "codex"):
            sid = f"unassigned-{engine}"
            chat = self.mgr.conversations.create(sid, None, engine)
            cwd = chat.data["cwd"]
            workspaces.append(cwd)
            self.assertTrue(Path(cwd).is_dir())
            self.assertTrue(self.mgr.cfg.path_allowed(cwd))
            self.assertIsNone(chat.snapshot()["folder"])
            await self.mgr.subscribe(self.conn, sid)
            await self.mgr.send(sid, "hello", None, engine=engine)
            await asyncio.wait_for(chat.task, 2)
            restored = Conversations(self.mgr).get(sid)
            self.assertIsNone(restored.snapshot()["folder"])
            self.assertEqual(restored.data["cwd"], cwd)
            self.assertTrue(any(i["kind"] == "text" for i in restored.items))
            self.assertIsNone(next(s for s in self.mgr.conversations.session_list() if s["id"] == sid)["folder"])
        self.assertNotEqual(*workspaces)

    async def test_folder_selection_keeps_chat_and_agent_settings(self):
        chat = self.mgr.conversations.create("choose-folder", None, "codex")
        workspace = chat.data["cwd"]
        child = chat.ensure_agent("codex")
        prefs = self.mgr.prefs.get(child).copy()
        chat.set_folder(self.temp.name)
        self.assertEqual(chat.sid, "choose-folder")
        self.assertEqual(chat.snapshot()["folder"], self.temp.name)
        self.assertEqual(self.mgr.codex.get(child)["cwd"], self.temp.name)
        self.assertEqual(self.mgr.prefs.get(child), prefs)
        chat.set_folder(None)
        self.assertIsNone(chat.snapshot()["folder"])
        self.assertEqual(chat.data["cwd"], workspace)
        self.assertEqual(self.mgr.codex.get(child)["cwd"], workspace)
        await self.mgr.send(chat.sid, "hello", None, engine="codex")
        await asyncio.wait_for(chat.task, 2)
        with self.assertRaisesRegex(ValueError, "до первого сообщения"):
            chat.set_folder(self.temp.name)

    async def test_existing_sessions_keep_their_folder(self):
        self.chat.data.pop("folder")
        self.chat.save()
        restored = Conversations(self.mgr).get("shared")
        self.assertEqual(restored.snapshot()["folder"], self.temp.name)

    async def test_first_message_lists_chat_before_worker_starts(self):
        self.assertEqual(self.mgr.conversations.session_list(), [])
        self.chat.data["updated"] = 1
        self.mgr.unsubscribe(self.conn, "shared")
        await self.mgr.send("shared", "Первый вопрос", None)
        await self.mgr.send("shared", "Ещё вопрос", None)
        self.assertEqual(FakeWorker.calls, [])
        messages = []
        while not self.conn.queue.empty():
            messages.append(self.conn.queue.get_nowait())
        self.assertEqual(messages.count({"type": "sessions_changed"}), 1)
        session, = self.mgr.conversations.session_list()
        self.assertEqual(session["title"], "Первый вопрос")
        self.assertTrue(session["running"])
        self.assertGreater(session["updated"], 1)
        await self.finish()

    async def test_chat_with_first_message_is_listed_before_model_reply(self):
        FakeWorker.gate = asyncio.Event()  # модель ещё не ответила
        self.assertEqual([s for s in self.mgr.conversations.session_list() if s["id"] == "shared"], [])
        await self.mgr.send("shared", "hello right now", None, engine="claude")
        listed = next(s for s in self.mgr.conversations.session_list() if s["id"] == "shared")
        self.assertEqual(listed["title"], "hello right now")
        messages = []
        while not self.conn.queue.empty():
            messages.append(self.conn.queue.get_nowait())
        self.assertIn({"type": "sessions_changed"}, messages)
        FakeWorker.gate.set()
        await self.finish()

    async def test_switch_packs_large_history_and_preserves_current_message(self):
        for n in range(195):
            self.chat.items.append({"kind": "tool", "id": f"tool:{n}", "engine": "claude",
                                    "name": "Read", "input": {"index": n},
                                    "result": "начало" + "Ж" * 15000 + f"конец {n}"})
        current = "Продолжай" + "!" * 900000
        await self.mgr.send("shared", current, None, engine="codex")
        await self.finish()
        prompt = FakeWorker.calls[-1][1]
        self.assertTrue(prompt.endswith(current))
        self.assertLessEqual(len(prompt.encode()), 1024 * 1024)
        prefix = prompt[:-len(current)]
        self.assertLessEqual(len(prefix.encode()), 256 * 1024)
        self.assertIn("history was shortened", prefix)
        start = prefix.index("\n[") + 1
        records = json.loads(prefix[start:prefix.index("\n</conversation_history>")])
        self.assertLess(len(records), 195)
        self.assertIn("конец 194", records[-1]["result"])
        self.assertEqual(self.chat.items[194]["result"], "начало" + "Ж" * 15000 + "конец 194")

    async def test_roundtrip_handoff_and_reload(self):
        await self.mgr.send("shared", "Design it", None, engine="claude")
        await self.finish()
        self.chat.select("codex")
        await self.mgr.send("shared", "Implement it", None, engine="codex")
        await self.finish()
        self.chat.select("claude")
        await self.mgr.send("shared", "Review it", None, engine="claude")
        await self.finish()
        prompts = [c[1] for c in FakeWorker.calls]
        self.assertEqual(prompts[0], "Design it")
        self.assertIn('"author": "claude"', prompts[1])
        self.assertIn("tests passed", prompts[1])
        self.assertNotIn("PRIVATE", prompts[1])
        self.assertIn('"author": "codex"', prompts[2])
        self.assertNotIn("Design it", prompts[2])
        self.assertEqual([i["text"] for i in self.chat.items if i["kind"] == "user"],
                         ["Design it", "Implement it", "Review it"])
        replies = [i for i in self.chat.items if i["kind"] == "text"]
        self.assertEqual(len({i["id"] for i in replies}), 3)
        self.assertTrue(all(i["text"] == "reply completed" for i in replies))
        restored = Conversations(self.mgr).get("shared")
        self.assertEqual(restored.items, self.chat.items)
        self.assertEqual(restored.data["agents"], self.chat.data["agents"])
        self.assertEqual(FakeWorker.max_running, 1)
        self.assertGreater(self.chat.data["updated"], 1_000_000_000_000)

    async def test_codex_skill_mentions_survive_reload_as_display_metadata(self):
        message = "Use $teamlead to check the plan."
        await self.mgr.send("shared", message, None, engine="codex", skill_mentions=["teamlead"])
        await self.finish()

        restored = Conversations(self.mgr).get("shared")
        item = next(i for i in restored.items if i["kind"] == "user")
        self.assertEqual(item["text"], message)
        self.assertEqual(item["skillMentions"], ["teamlead"])
        self.assertEqual(FakeWorker.calls[-1][1], message)

    async def test_api_slash_skill_uses_project_or_personal_instructions_for_current_turn(self):
        project = Path(self.temp.name)
        user = project / "personal-skills"
        self.mgr.cfg.idle_timeout = 60
        paths = {
            project / ".agents/skills/review/SKILL.md": ("Project review", "PROJECT_BODY"),
            user / "review/SKILL.md": ("Personal review", "SHADOWED_BODY"),
            user / "plan/SKILL.md": ("Personal planning", "PERSONAL_BODY"),
            project / ".claude/skills/check/SKILL.md": ("Claude check", "CLAUDE_BODY"),
        }
        for path, (description, body) in paths.items():
            path.parent.mkdir(parents=True)
            path.write_text(f"---\ndescription: {description}\n---\n{body}\n", encoding="utf-8")
        sent = []

        def stream_step(protocol, url, token, model, system, messages, *args):
            sent.append((model, messages))
            return {"text": "OK", "reasoning": "", "tool_calls": [], "usage": {}}

        with (patch("app.skills.CODEX_USER_DIR", user),
              patch("app.skills.CODEX_LEGACY_DIR", project / "legacy-skills"),
              patch("app.skills.USER_DIR", project / "claude-skills"),
              patch("app.integrations.providers.fetch_models", return_value=[{"value": "vendor/model"}]),
              patch("app.providers.stream_step", side_effect=stream_step)):
            await self.mgr.accounts.create_api("OpenRouter", "https://provider.test/v1", "test-token")
            self.chat.select("api")
            caps = await self.mgr.capabilities("shared", None)
            commands = {skill["name"]: skill["description"] for skill in caps["commands"]}
            self.assertEqual(commands, {"review": "Project review", "plan": "Personal planning", "check": "Claude check"})
            message = "Use /review and /plan and /check. Read /review/file."
            await self.mgr.send("shared", message, None, engine="api", skill_mentions=["review", "plan", "check"])
            await self.finish()
            await self.mgr.send("shared", "Follow-up without a skill", None, engine="api")
            await self.finish()

        self.assertEqual([model for model, _ in sent], ["vendor/model", "vendor/model"])
        request = sent[0][1][-1]["content"]
        for body in ("PROJECT_BODY", "PERSONAL_BODY", "CLAUDE_BODY"):
            self.assertIn(body, request)
            self.assertNotIn(body, str(sent[1][1]))
        self.assertNotIn("SHADOWED_BODY", request)
        self.assertEqual(request.count("PROJECT_BODY"), 1)
        item = next(i for i in self.chat.items if i["kind"] == "user")
        self.assertEqual(item["text"], message)
        self.assertEqual(item["skillMentions"], ["review", "plan", "check"])

    async def test_queued_target_and_context_are_fixed(self):
        FakeWorker.gate = asyncio.Event()
        await self.mgr.send("shared", "first", None, engine="claude")
        await asyncio.sleep(.01)
        self.chat.select("codex")
        await self.mgr.send("shared", "second", None, engine="codex")
        self.chat.select("claude")
        await self.mgr.send("shared", "third", None, engine="claude")
        FakeWorker.gate.set()
        await self.finish()
        self.assertEqual([c[0] for c in FakeWorker.calls], [self.chat.ensure_agent(e) for e in ("claude", "codex", "claude")])
        self.assertNotIn("second", FakeWorker.calls[0][1])
        self.assertNotIn("third", FakeWorker.calls[1][1])
        self.assertIn("reply completed", FakeWorker.calls[1][1])
        self.assertIn('"author": "codex"', FakeWorker.calls[2][1])
        self.assertIn('"text": "second"', FakeWorker.calls[2][1])
        self.assertEqual(FakeWorker.max_running, 1)

    async def test_stop_cancels_queue_and_routes_permission(self):
        FakeWorker.gate = asyncio.Event()
        await self.mgr.send("shared", "first", None, engine="claude")
        await asyncio.sleep(.01)
        self.chat.select("codex")
        await self.mgr.send("shared", "cancel me", None, engine="codex")
        self.assertTrue(self.mgr.resolve("shared", "permission-token", "allow", None, None))
        await self.mgr.stop("shared")
        await self.finish()
        self.assertEqual(len(FakeWorker.calls), 1)
        self.assertTrue(next(i for i in self.chat.items if i.get("text") == "cancel me")["cancelled"])
        self.assertEqual(self.chat.data["agents"]["claude"]["cursor"], 0)
        self.assertFalse(self.chat.busy)

    async def test_cancel_queued_message_keeps_others(self):
        FakeWorker.gate = asyncio.Event()
        await self.mgr.send("shared", "first", None, engine="claude")
        await asyncio.sleep(.01)
        await self.mgr.send("shared", "drop me", None, engine="claude")
        await self.mgr.send("shared", "keep me", None, engine="claude")
        items = {i.get("text"): i for i in self.chat.items if i.get("kind") == "user"}
        self.assertTrue(items["drop me"]["queued"])
        self.assertTrue(items["keep me"]["queued"])
        self.assertTrue(self.mgr.cancel_queued("shared", items["drop me"]["id"]))
        self.assertTrue(items["drop me"]["cancelled"])
        self.assertFalse(items["drop me"]["queued"])
        self.assertEqual(self.chat.state()["queued"], 1)
        self.assertFalse(self.mgr.cancel_queued("shared", items["drop me"]["id"]))
        FakeWorker.gate.set()
        await self.finish()
        prompts = [c[1] for c in FakeWorker.calls]
        self.assertEqual(prompts[0], "first")
        self.assertTrue(prompts[1].endswith("keep me"))
        self.assertEqual(len(prompts), 2)

    async def test_send_queued_now_interrupts_turn_and_moves_message_first(self):
        FakeWorker.gate = asyncio.Event()
        await self.mgr.send("shared", "first", None, engine="claude")
        await asyncio.sleep(.01)
        await self.mgr.send("shared", "second", None, engine="claude")
        await self.mgr.send("shared", "third", None, engine="claude")
        items = {i.get("text"): i for i in self.chat.items if i.get("kind") == "user"}
        self.assertTrue(items["third"]["queued"])
        self.assertTrue(await self.mgr.send_queued_now("shared", items["third"]["id"]))
        self.assertEqual(FakeWorker.stops, [self.chat.ensure_agent("claude")])
        await self.finish()
        prompts = [c[1] for c in FakeWorker.calls]
        self.assertEqual(prompts[0], "first")
        self.assertTrue(prompts[1].endswith("third"))
        self.assertNotIn('"text": "second"', prompts[1])  # второе сообщение ещё в очереди
        self.assertTrue(prompts[2].endswith("second"))

    async def test_promoted_session_keeps_shared_snapshot(self):
        # Native ID and public ID coincide when importing a legacy conversation.
        self.mgr.conversations.chats.pop("shared")
        self.chat = self.mgr.conversations.create("shared", self.temp.name, "claude", [], "shared")
        await self.mgr.send("shared", "hello", None, engine="claude")
        await self.finish()
        messages = []
        while not self.conn.queue.empty():
            messages.append(self.conn.queue.get_nowait())
        self.assertTrue(all(m.get("unified") for m in messages if m["type"] == "snapshot"))
        self.assertIn({"type": "status", "sid": "shared", "running": False}, messages)


    async def restart_before_dispatch(self, *messages):
        for text in messages:
            self.chat.send(text, [], [], "claude")
        self.chat.task.cancel()
        await asyncio.gather(self.chat.task, return_exceptions=True)
        self.mgr.conversations = Conversations(self.mgr)
        self.chat = self.mgr.conversations.get("shared")

    async def test_two_restarts_preserve_each_queued_turn_and_priority(self):
        for text in ["A", "B", "C", "removed"]:
            self.chat.send(text, [], [], "claude")
        self.assertTrue(await self.chat.send_queued_now(self.chat.items[2]["id"]))
        self.assertTrue(self.chat.cancel_queued(self.chat.items[3]["id"]))
        self.chat.task.cancel()
        await asyncio.gather(self.chat.task, return_exceptions=True)
        for _ in range(2):
            self.mgr.conversations = Conversations(self.mgr)
        self.chat = self.mgr.conversations.get("shared")
        self.assertEqual(self.mgr.resume_turns(), ["shared"])
        await self.finish()
        self.assertEqual([text for _, text, _ in FakeWorker.calls], ["C", "A", "B"])
        self.assertIsNone(Conversations(self.mgr).get("shared").resume_pending)


    async def test_queue_controls_during_recovery_survive_another_restart(self):
        await self.restart_before_dispatch("first", "second", "third")
        self.assertTrue(self.chat.cancel_queued(self.chat.items[1]["id"]))
        self.assertTrue(await self.chat.send_queued_now(self.chat.items[2]["id"]))
        self.mgr.conversations = Conversations(self.mgr)
        self.chat = self.mgr.conversations.get("shared")
        self.assertEqual(self.mgr.resume_turns(), ["shared"])
        await self.finish()
        self.assertEqual([text for _, text, _ in FakeWorker.calls], ["third", "first"])


    async def test_transient_save_failure_retries_without_duplicate_dispatch(self):
        await self.restart_before_dispatch("first", "second")
        with patch.object(self.chat, "save", side_effect=OSError("disk busy")):
            with self.assertLogs("app.runner", level="ERROR"):
                self.assertEqual(self.mgr.resume_turns(), [])
        self.assertFalse(self.chat.busy)
        self.assertTrue(self.chat.resume_pending)
        self.assertEqual(self.mgr.resume_turns(), ["shared"])
        await self.finish()
        self.assertEqual([text for _, text, _ in FakeWorker.calls], ["first", "second"])

    async def test_busy_recovery_keeps_background_work_for_the_same_request(self):
        await self.restart_before_dispatch("first")
        child = self.chat.ensure_agent("claude")
        self.lost_agent(child)
        self.chat.busy = True
        asyncio.get_running_loop().call_later(.1, setattr, self.chat, "busy", False)
        self.assertEqual(await asyncio.wait_for(self.mgr.resume_interrupted(), 3), ["shared"])
        await self.finish()
        self.assertEqual(len(FakeWorker.calls), 1)
        self.assertIn("ada556", FakeWorker.calls[0][1])

    async def test_stop_before_recovery_prevents_another_restart(self):
        await self.restart_before_dispatch("first", "second")
        await self.chat.stop()
        self.assertIsNone(Conversations(self.mgr).get("shared").resume_pending)

    async def test_move_before_recovery_clears_old_child(self):
        await self.restart_before_dispatch("first")
        await self.chat.move(None)
        self.assertIsNone(Conversations(self.mgr).get("shared").resume_pending)

    async def test_stop_during_worker_creation_survives_reload(self):
        entered, release = asyncio.Event(), asyncio.Event()
        original = self.mgr._worker

        async def delayed(*args):
            entered.set()
            await release.wait()
            return await original(*args)

        with patch.object(self.mgr, "_worker", side_effect=delayed):
            self.chat.send("cancel me", [], [], "claude")
            await asyncio.wait_for(entered.wait(), 2)
            await self.chat.stop()
            self.assertIsNone(Conversations(self.mgr).get("shared").resume_pending)
            release.set()
            await self.finish()
        self.assertFalse(self.chat.busy)
        self.assertEqual(FakeWorker.calls, [])
        self.chat.send("next", [], [], "claude")
        await self.finish()
        self.assertEqual(len(FakeWorker.calls), 1)

    async def test_manual_send_supersedes_recovery_before_watchdog(self):
        await self.restart_before_dispatch("old")
        self.chat.send("current", [], [], "claude")
        self.assertEqual(self.mgr.resume_turns(), [])
        await self.finish()
        self.assertEqual([text for _, text, _ in FakeWorker.calls], ["current"])

    async def test_pending_compact_is_skipped_after_two_restarts(self):
        await self.restart_before_dispatch("/compact")
        self.assertIsNone(self.chat.resume_pending)
        self.assertIsNone(Conversations(self.mgr).get("shared").resume_pending)

    async def test_limit_resume_and_restart_deliver_one_continuation_then_queue(self):
        FakeWorker.gate = asyncio.Event()
        self.chat.send("first", [], [], "claude")
        while not FakeWorker.calls:
            await asyncio.sleep(.001)
        self.chat.send("second", [], [], "claude")
        await self.mgr.shutdown()
        self.mgr = Manager(self.cfg)
        self.chat = self.mgr.conversations.get("shared")
        FakeWorker.gate, FakeWorker.calls = None, []
        self.mgr.limit_waits.items["shared"] = {"engine": "claude"}
        self.assertEqual(await self.mgr.resume_interrupted(), [])
        await self.mgr.limit_waits.resume("shared")
        self.assertEqual(self.mgr.resume_turns(), [])
        await self.finish()
        prompts = [text for _, text, _ in FakeWorker.calls]
        self.assertEqual(len(prompts), 2)
        self.assertIn("лимита подписки", prompts[0])
        self.assertNotIn('"text": "second"', prompts[0])
        self.assertEqual(prompts[1], "second")

    async def test_restart_marks_interruption_without_replaying_edits(self):
        self.chat.data["running"] = True
        self.chat.data["items"] = [{"kind": "text", "id": "partial", "text": "partial", "streaming": True}]
        path = self.mgr.conversations.root / "shared.json"
        path.write_text(json.dumps(self.chat.data), "utf-8")
        restored = Conversations(self.mgr).get("shared")
        self.assertFalse(restored.busy)
        self.assertTrue(restored.queue.empty())
        self.assertNotIn("streaming", restored.items[0])
        self.assertEqual(restored.items[-1]["kind"], "note")

    async def test_restart_continues_interrupted_turn_automatically(self):
        FakeWorker.gate = asyncio.Event()
        images = [{"media_type": "image/png", "data": "aW1hZ2U="}]
        await self.mgr.send("shared", "long task", None, images, engine="claude")
        await asyncio.sleep(.02)
        child = self.chat.ensure_agent("claude")
        self.assertEqual(self.chat.data["active"]["sid"], child)
        await self.mgr.shutdown()
        data = json.loads((self.mgr.conversations.root / "shared.json").read_text("utf-8"))
        self.assertEqual(data["active"]["engine"], "claude")
        self.assertEqual(data["active"]["sid"], child)
        self.assertFalse(data["running"])
        self.assertNotIn("Отправьте задачу повторно", json.dumps(data, ensure_ascii=False))
        FakeWorker.gate = None
        FakeWorker.calls = []
        mgr = Manager(self.mgr.cfg)
        try:
            restored = mgr.conversations.get("shared")
            self.assertTrue(restored.resume_pending)
            self.assertEqual(restored.items[-1]["text"], RESUME_NOTE)
            self.assertEqual(mgr.resume_turns(), ["shared"])
            await asyncio.wait_for(restored.task, 2)
            self.assertEqual(FakeWorker.calls[-1][2], images)
            self.assertTrue(FakeWorker.calls[-1][1].startswith(RESUME_PROMPT))
            self.assertIn("long task", FakeWorker.calls[-1][1])  # сервер мог упасть до записи сообщения агентом
            self.assertNotIn("active", restored.data)
            self.assertFalse(restored.busy)
            agent = restored.data["agents"]["claude"]
            user = next(i for i in restored.items if i.get("kind") == "user")
            self.assertIn(user["id"], agent["seen_users"])
            self.assertEqual(agent["cursor"], len(restored.items))
            self.assertEqual(mgr.resume_turns(), [])
        finally:
            await mgr.shutdown()

    async def test_restart_requeues_messages_queued_behind_interrupted_turn(self):
        FakeWorker.gate = asyncio.Event()
        await self.mgr.send("shared", "first task", None, engine="claude")
        await asyncio.sleep(.02)
        await self.mgr.send("shared", "second task", None, engine="claude")
        await self.mgr.shutdown()
        FakeWorker.gate = None
        FakeWorker.calls = []
        mgr = Manager(self.mgr.cfg)
        try:
            restored = mgr.conversations.get("shared")
            self.assertEqual(mgr.resume_turns(), ["shared"])
            await asyncio.wait_for(restored.task, 2)
            self.assertEqual(len(FakeWorker.calls), 2)
            self.assertTrue(FakeWorker.calls[0][1].startswith(RESUME_PROMPT))
            self.assertIn("first task", FakeWorker.calls[0][1])
            self.assertNotIn("second task", FakeWorker.calls[0][1])
            self.assertEqual(FakeWorker.calls[1][1], "second task")
            self.assertFalse(restored.busy)
            agent = restored.data["agents"]["claude"]
            user_ids = [i["id"] for i in restored.items if i.get("kind") == "user"]
            self.assertEqual(set(agent["seen_users"]), set(user_ids))
        finally:
            await mgr.shutdown()

    async def test_restart_runs_saved_message_that_never_started(self):
        self.chat.data["running"] = True
        self.chat.items.append({"kind": "user", "id": "u:late", "text": "late saved", "images": 0, "media": [], "engine": "claude"})
        (self.mgr.conversations.root / "shared.json").write_text(json.dumps(self.chat.data), "utf-8")
        FakeWorker.calls = []
        mgr = Manager(self.mgr.cfg)
        try:
            restored = mgr.conversations.get("shared")
            self.assertEqual(restored.resume_pending["kind"], "pending")
            self.assertEqual(mgr.resume_turns(), ["shared"])
            await asyncio.wait_for(restored.task, 2)
            self.assertEqual(FakeWorker.calls[-1][1], "late saved")
            self.assertNotIn("active", restored.data)
            self.assertEqual(restored.data["agents"]["claude"]["cursor"], len(restored.items))
        finally:
            await mgr.shutdown()

    async def test_restart_recovers_chat_interrupted_by_previous_server_version(self):
        chat = self.mgr.conversations.create("legacy", self.temp.name, "claude")
        child = chat.ensure_agent("claude")
        chat.items.append({"kind": "user", "id": "u:old", "text": "old task", "images": 0, "media": [], "engine": "claude"})
        chat.items.append({"kind": "note", "id": "n:old", "text": "Выполнение прервано остановкой сервера. Отправьте задачу повторно."})
        chat.data["updated"] = int(__import__("time").time() * 1000)
        chat.data["running"] = False
        chat.save()
        FakeWorker.calls = []
        mgr = Manager(self.mgr.cfg)
        try:
            restored = mgr.conversations.get("legacy")
            self.assertEqual(restored.resume_pending, {"kind": "active", "engine": "claude", "sid": child, "user_id": "u:old"})
            self.assertNotIn("Отправьте задачу повторно", json.dumps(restored.items, ensure_ascii=False))
            self.assertEqual(restored.items[-1]["text"], RESUME_NOTE)
            self.assertEqual(mgr.resume_turns(), ["legacy"])
            await asyncio.wait_for(restored.task, 2)
            self.assertTrue(FakeWorker.calls[-1][1].startswith(RESUME_PROMPT))
            self.assertIn("u:old", restored.data["agents"]["claude"]["seen_users"])
        finally:
            await mgr.shutdown()

    def lost_agent(self, sid):
        self.mgr.agents.upsert(sid, "toolu_design", engine="claude", kind="agent", background=True,
                               status="running", description="Дизайн", agent_id="ada556")
        self.mgr.agents.flush()

    async def test_restart_gives_one_order_for_turn_and_its_background_work(self):
        FakeWorker.gate = asyncio.Event()
        await self.mgr.send("shared", "long task", None, engine="claude")
        await asyncio.sleep(.02)
        self.lost_agent(self.chat.ensure_agent("claude"))
        await self.mgr.shutdown()
        FakeWorker.gate, FakeWorker.calls = None, []
        mgr = Manager(self.mgr.cfg)
        try:
            self.assertEqual(await mgr.resume_interrupted(), ["shared"])
            restored = mgr.conversations.get("shared")
            await asyncio.wait_for(restored.task, 2)
            self.assertEqual(len(FakeWorker.calls), 1)  # не второе поручение про фоновую работу
            prompt = FakeWorker.calls[0][1]
            self.assertTrue(prompt.startswith(RESUME_PROMPT))
            self.assertIn("«Дизайн» (agentId ada556)", prompt)
        finally:
            await mgr.shutdown()

    async def test_restart_continues_turn_the_agent_started_itself(self):
        await self.mgr.send("shared", "done long ago", None, engine="claude")
        await self.finish()
        child = self.chat.ensure_agent("claude")
        self.chat.receive(child, {"type": "event", "ev": {"op": "state", "running": True}})
        self.assertTrue(self.chat.busy)
        await asyncio.sleep(0)
        await self.mgr.send("shared", "sent meanwhile", None, engine="claude")
        await self.mgr.shutdown()
        FakeWorker.calls = []
        mgr = Manager(self.mgr.cfg)
        try:
            self.assertEqual(mgr.resume_turns(), ["shared"])
            restored = mgr.conversations.get("shared")
            await asyncio.wait_for(restored.task, 2)
            self.assertEqual([c[1] for c in FakeWorker.calls], [RESUME_PROMPT, "sent meanwhile"])
            self.assertNotIn("active", restored.data)
        finally:
            await mgr.shutdown()

    async def test_follow_up_turn_leaves_no_marker_when_finished(self):
        child = self.chat.ensure_agent("claude")
        self.chat.receive(child, {"type": "event", "ev": {"op": "state", "running": True}})
        self.assertTrue(self.chat.data["active"]["follow"])
        self.chat.receive(child, {"type": "event", "ev": {"op": "state", "running": False}})
        await self.finish()
        self.assertNotIn("active", self.chat.data)
        self.assertIsNone(Conversations(self.mgr).get("shared").resume_pending)

    async def test_restart_delivers_message_that_waited_for_cli_update(self):
        self.mgr.cli_paused["claude"] = asyncio.Event()
        await self.mgr.send("shared", "after update", None, engine="claude")
        await asyncio.sleep(.02)
        self.assertEqual(FakeWorker.calls, [])
        await self.mgr.shutdown()
        self.assertNotIn("Отправьте задачу повторно", json.dumps(self.chat.items, ensure_ascii=False))
        mgr = Manager(self.mgr.cfg)
        try:
            self.assertEqual(mgr.resume_turns(), ["shared"])
            restored = mgr.conversations.get("shared")
            await asyncio.wait_for(restored.task, 2)
            self.assertEqual([c[1] for c in FakeWorker.calls], ["after update"])
        finally:
            await mgr.shutdown()

    async def test_restart_does_not_turn_compact_into_a_task(self):
        FakeWorker.gate = asyncio.Event()
        self.chat.select("codex")
        await self.mgr.compact("shared")
        await asyncio.sleep(.02)
        await self.mgr.shutdown()
        self.assertIsNone(Conversations(self.mgr).get("shared").resume_pending)

    async def test_new_agents_inherit_their_last_model_and_effort(self):
        (self.mgr.cfg.data_dir / "models.json").write_text(json.dumps([
            {"value": "opus", "supportedEffortLevels": ["high", "max"]}]))
        await self.mgr.set_prefs("shared", "opus", None, "max")
        self.chat.select("codex")
        with patch("app.runner.codex_models", return_value=[{"value": "codex-model", "supportedEffortLevels": ["ultra"]}]):
            await self.mgr.set_prefs("shared", "codex-model", None, "ultra")
        other = self.mgr.conversations.create("other", self.temp.name, "claude")
        self.assertEqual(other.snapshot()["prefs"]["model"], "opus")
        self.assertEqual(other.snapshot()["prefs"]["effort"], "max")
        other.select("codex")
        self.assertEqual(other.snapshot()["prefs"]["model"], "codex-model")
        self.assertEqual(other.snapshot()["prefs"]["effort"], "ultra")
        self.chat.select("claude")
        await self.mgr.set_prefs("shared", None, None, "high")
        other.select("claude")
        self.assertEqual(other.snapshot()["prefs"]["effort"], "max")
        self.assertEqual(self.chat.snapshot()["prefs"]["effort"], "high")
        latest = self.mgr.conversations.create("latest", self.temp.name, "claude")
        self.assertEqual(latest.snapshot()["prefs"]["effort"], "high")

    async def test_images_follow_the_handoff(self):
        image = {"media_type": "image/png", "data": "aW1hZ2U="}
        await self.mgr.send("shared", "Look at this", None, [image], engine="claude")
        await self.finish()
        self.chat.select("codex")
        await self.mgr.send("shared", "Implement the screenshot", None, engine="codex")
        await self.finish()
        self.assertEqual(FakeWorker.calls[1][2], [image])

    async def test_compact_keeps_native_command_and_does_not_advance_cursor(self):
        self.chat.select("codex")
        await self.mgr.send("shared", "hello", None, engine="codex")
        await self.finish()
        cursor = self.chat.data["agents"]["codex"]["cursor"]
        await self.mgr.compact("shared")
        await self.finish()
        self.assertEqual(FakeWorker.calls[-1][1], "/compact")
        self.assertEqual(self.chat.data["agents"]["codex"]["cursor"], cursor)

    async def test_deleted_chats_hide_children_and_cannot_resume(self):
        self.chat.send("hello", [], [], "claude")
        await self.finish()
        self.chat.data["deleted"] = True
        self.chat.save()
        restored = Conversations(self.mgr)
        self.assertEqual(restored.session_list(), [])
        self.assertIn(self.chat.ensure_agent("claude"), restored.owners)
        with self.assertRaises(ValueError):
            restored.get("shared")

    @staticmethod
    def apply_messages(messages):
        """Как клиент: снимок чата, затем события подряд по seq; разрыв seq — ошибка."""
        snapshot, items, seq = None, None, None
        for msg in messages:
            if msg.get("type") == "snapshot":
                snapshot, items, seq = msg, json.loads(json.dumps(msg["items"])), msg["seq"]
            elif msg.get("type") == "event" and snapshot is not None:
                assert msg["seq"] == seq + 1, (seq, msg["seq"])
                seq = msg["seq"]
                ev = msg["ev"]
                if ev["op"] == "add" and ev["item"]["kind"] != "user":
                    items.append(ev["item"])
                elif ev["op"] == "patch":
                    item = next(i for i in items if i["id"] == ev["id"])
                    item.update(ev["set"])
                elif ev["op"] == "delta":
                    item = next(i for i in items if i["id"] == ev["id"])
                    item["text"] += ev["text"]
        assert snapshot is not None
        return snapshot, items

    async def test_subscribe_during_turn_keeps_completion_events(self):
        FakeWorker.gate = asyncio.Event()
        await self.mgr.send("shared", "work", None, engine="claude")
        await asyncio.sleep(.02)
        real = self.mgr.agents.snapshot
        entered, release = asyncio.Event(), asyncio.Event()

        async def slow_snapshot(sid):
            entered.set()
            await release.wait()
            return await real(sid)

        late = Conn()
        self.mgr.connect(late)
        with patch.object(self.mgr.agents, "snapshot", side_effect=slow_snapshot):
            sub = asyncio.create_task(self.mgr.subscribe(late, "shared"))
            await entered.wait()
            FakeWorker.gate.set()  # ход завершается, пока читаются исполнители
            await asyncio.sleep(.05)
            release.set()
            await sub
        await self.finish()
        messages = []
        while not late.queue.empty():
            messages.append(late.queue.get_nowait())
        _, items = self.apply_messages(messages)
        reply = next((i for i in items if i.get("id", "").endswith(":reply")), None)
        self.assertIsNotNone(reply, "подписчик пропустил ответ хода")
        self.assertEqual(reply["text"], "reply completed")
        self.assertFalse(reply.get("streaming"))
        self.assertIn("shared", [c.sid for c in self.mgr.conversations.chats.values() if c.sid == "shared"])

    async def test_finish_clears_stuck_streaming_with_patch_event(self):
        FakeWorker.gate = asyncio.Event()
        await self.mgr.send("shared", "work", None, engine="claude")
        await asyncio.sleep(.02)
        self.chat.add({"kind": "thinking", "id": "stuck", "text": "думаю", "streaming": True})
        FakeWorker.gate.set()
        await self.finish()
        messages = []
        while not self.conn.queue.empty():
            messages.append(self.conn.queue.get_nowait())
        _, items = self.apply_messages(messages)
        stuck = next(i for i in items if i["id"] == "stuck")
        self.assertFalse(stuck.get("streaming"))

    async def test_invalid_legacy_id_cannot_write_outside_store(self):
        with self.assertRaises(ValueError):
            await self.mgr.conversations.promote("../outside", self.temp.name)


if __name__ == "__main__":
    unittest.main()
