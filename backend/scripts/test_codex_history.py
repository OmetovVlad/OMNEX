import json
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from app import codex, codex_history


def event(kind, **payload):
    return {"type": kind, "payload": payload}


def completed(kind, content):
    return event("event_msg", type="item_completed", item={"id": str(uuid.uuid4()), "type": kind, "content": content})


def heartbeat(message, decision="DONT_NOTIFY"):
    return (f"<heartbeat>\n<automation_id>check</automation_id>\n<decision>{decision}</decision>\n"
            f"<message>{message}</message>\n</heartbeat>")


class CodexHistoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.home = root / ".codex"
        self.data = root / "data"
        self.project = root / "Проект"
        (self.home / "sessions").mkdir(parents=True)
        home_override = patch.object(codex, "CODEX_HOME", self.home)
        home_override.start()
        self.addCleanup(home_override.stop)

    def write_chat(self, cwd, records, **meta):
        sid = str(uuid.uuid4())
        path = self.home / "sessions" / f"rollout-2026-01-01-{sid}.jsonl"
        header = event("session_meta", id=sid, cwd=str(cwd), timestamp="2026-01-01T10:00:00Z", **meta)
        path.write_text("\n".join(json.dumps(row) for row in [header, *records]) + "\n", encoding="utf-8")
        return sid, path

    def store(self):
        return codex.Store(self.data, native_allowed=lambda path: path == str(self.project))

    def test_existing_chat_opens_with_messages_from_old_and_new_versions(self):
        sid, path = self.write_chat(self.project, [
            event("event_msg", type="user_message", message="Старый вопрос"),
            event("event_msg", type="agent_message", message="Старый ответ"),
            event("event_msg", type="task_complete"),
            event("response_item", type="message", role="user", content=[{"type": "input_text", "text": "Новый вопрос"}]),
            completed("UserMessage", [{"type": "text", "text": "Новый вопрос"}, {"type": "local_image", "path": "img.png"}]),
            completed("AgentMessage", [{"type": "Text", "text": "Новый ответ"}]),
            event("response_item", type="message", role="assistant", content=[{"type": "output_text", "text": "Новый ответ"}]),
        ], source="cli")
        (self.home / "session_index.jsonl").write_text(json.dumps({"id": sid, "thread_name": "Название из Codex"}), "utf-8")
        before = path.read_bytes()
        store = self.store()
        [summary] = store.list()
        self.assertEqual((summary["id"], summary["cwd"], summary["title"]), (sid, str(self.project), "Название из Codex"))
        chat = store.get(sid)
        self.assertEqual(chat["thread"], sid)
        self.assertEqual([(i["kind"], i["text"]) for i in chat["items"]],
                         [("user", "Старый вопрос"), ("text", "Старый ответ"), ("user", "Новый вопрос"), ("text", "Новый ответ")])
        self.assertEqual(chat["items"][2]["images"], 1)
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(store.path(sid).exists())

    def test_scheduled_runs_keep_mixed_messages_once_and_in_order(self):
        quiet = heartbeat("Всё работает")
        notice = heartbeat("Нужна проверка", "NOTIFY")
        sid, path = self.write_chat(self.project, [
            event("event_msg", type="user_message", message="Следи за сайтом"),
            event("event_msg", type="task_complete"),
            event("event_msg", type="task_started", turn_id="first", started_at=1797872400),
            completed("CommandExecution", []),
            completed("AgentMessage", [{"type": "Text", "text": quiet}]),
            event("response_item", type="message", role="assistant", content=[{"type": "output_text", "text": quiet}]),
            event("event_msg", type="task_complete", last_agent_message=quiet),
            event("event_msg", type="task_started", turn_id="next", started_at=1797873000),
            event("event_msg", type="agent_message", message=quiet),
            # В этой версии нет task_complete между ходами.
            {"timestamp": "2026-12-21T17:20:00Z", **event("event_msg", type="task_started", turn_id="alert")},
            event("response_item", type="message", role="user", content=[{"type": "input_text", "text": "Проверь сайт"}]),
            completed("AgentMessage", [{"type": "Text", "text": "Проверяю"}]),
            event("event_msg", type="agent_message", message="Проверяю"),
            event("response_item", type="message", role="assistant", content=[{"type": "output_text", "text": notice}]),
            event("event_msg", type="task_complete", last_agent_message=notice),
        ])
        before = path.read_bytes()
        items = self.store().get(sid)["items"]
        self.assertEqual([it.get("text", it["kind"]) for it in items],
                         ["Следи за сайтом", "tool", quiet, quiet, "Проверь сайт", "Проверяю", notice])
        self.assertEqual([it["timestamp"] for it in items if it["kind"] == "text"],
                         [1797872400000, 1797873000000, 1797873600000, 1797873600000])
        self.assertEqual(items[1]["turnId"], items[2]["turnId"])
        self.assertNotEqual(items[2]["turnId"], items[3]["turnId"])
        self.assertEqual(items[4]["turnId"], items[-1]["turnId"])
        self.assertEqual(path.read_bytes(), before)

    def test_scheduled_result_only_in_completion_and_legacy_timestamps(self):
        quiet = heartbeat("Изменений нет")
        sid, _ = self.write_chat(self.project, [
            event("event_msg", type="user_message", message="Проверяй"),
            event("event_msg", type="task_complete", started_at=1797872400, last_agent_message=quiet),
            {"timestamp": "2026-12-21T17:10:00Z", **event("event_msg", type="agent_message", message=quiet)},
            event("event_msg", type="task_complete", last_agent_message=quiet),
            event("event_msg", type="item_completed", item={"type": "agentMessage", "id": "copy", "text": quiet},
                  started_at_ms=1797873600000),
            event("event_msg", type="task_complete", thread_id="another-thread", last_agent_message="чужой ответ"),
        ])
        items = self.store().get(sid)["items"]
        self.assertEqual([(i["text"], i["timestamp"]) for i in items if i["kind"] == "text"],
                         [(quiet, 1797872400000), (quiet, 1797873000000), (quiet, 1797873600000)])

    def test_partial_ui_history_deduplicates_by_message_id_before_text(self):
        sid, _ = self.write_chat(self.project, [
            event("event_msg", type="user_message", message="Следи за сайтом"),
            event("response_item", type="message", role="assistant", id="a", content="Проверяю"),
            completed("CommandExecution", []),
            event("response_item", type="message", role="assistant", id="b", content="Проверяю"),
            event("event_msg", type="item_completed", item={"type": "agentMessage", "id": "b", "text": "Проверяю"}),
            event("response_item", type="message", role="assistant", id="c", content="Сырой ответ"),
            event("event_msg", type="item_completed", item={"type": "agentMessage", "id": "c", "text": "Итог"}),
            event("event_msg", type="task_complete", last_agent_message="Сырой ответ"),
        ])
        items = self.store().get(sid)["items"]
        self.assertEqual([it.get("text", it["kind"]) for it in items],
                         ["Следи за сайтом", "Проверяю", "tool", "Проверяю", "Итог"])

    def test_image_wrappers_do_not_duplicate_or_truncate_user_text(self):
        text = "<image example> — это пример"
        image = {"type": "input_image", "image_url": "data:image/png;base64,AAAA"}
        raw = event("response_item", type="message", role="user", content=[
            {"type": "input_text", "text": text}, {"type": "input_text", "text": "<image name=[Image #1]>"},
            image, {"type": "input_text", "text": "</image>"},
        ])
        sid, _ = self.write_chat(self.project, [
            raw, completed("UserMessage", [{"type": "text", "text": text}, {"type": "local_image"}]),
            event("event_msg", type="task_complete"), raw,
        ])
        items = self.store().get(sid)["items"]
        self.assertEqual([(it["text"], it["images"]) for it in items], [(text, 1), (text, 1)])

    def test_only_allowed_chat_projects_are_listed(self):
        prompt = [event("event_msg", type="user_message", message="Вопрос")]
        shown, _ = self.write_chat(self.project, prompt, source="vscode")
        blocked, _ = self.write_chat(self.project.parent / "Private", prompt, source="cli")
        self.write_chat(self.project, prompt, originator="claude_web")
        self.write_chat(self.project, prompt, source={"subagent": {"thread_spawn": {"parent_thread_id": shown}}})
        self.write_chat(self.project, [], source="cli")
        store = self.store()
        self.assertEqual([s["id"] for s in store.list()], [shown])
        self.assertIsNone(store.get(blocked))

    def test_existing_web_copy_is_not_duplicated_and_delete_stays_deleted(self):
        sid, path = self.write_chat(self.project, [event("event_msg", type="user_message", message="Вопрос")])
        store = self.store()
        data = store.get(sid)
        data["id"] = "web-chat"
        store.save(data)
        self.assertEqual([s["id"] for s in store.list()], ["web-chat"])
        store.delete("web-chat")
        self.assertEqual(self.store().list(), [])
        self.assertIsNone(self.store().get(sid))
        self.assertTrue(path.is_file())


if __name__ == "__main__":
    unittest.main()
