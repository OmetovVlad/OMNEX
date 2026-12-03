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
