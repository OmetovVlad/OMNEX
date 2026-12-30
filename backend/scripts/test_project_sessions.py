"""Привязка чатов к проекту и папке: создание, смена папки до первого сообщения, фильтр списка."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="project-sessions-data-"))

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient

from app import main, sessinfo
from app.api.dependencies import require_auth
from app.config import Config
from app.runner import Manager
from app.services.chat_sync import ChatSync
from app.services.session_queries import SessionQueryService


class ProjectSessionTests(unittest.TestCase):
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
        self.scenarios = SimpleNamespace(session_links=lambda: {})
        jobs = {k: SimpleNamespace(run_links=lambda *args: {}) for k in ("claude", "codex", "api")}
        chat_sync = ChatSync(SessionQueryService(self.cfg, self.mgr, jobs, self.scenarios).list_sessions)
        app = main.create_app(
            SimpleNamespace(cfg=self.cfg, mgr=self.mgr, jobs=jobs, scenarios=self.scenarios, chat_sync=chat_sync)
        )
        app.dependency_overrides[require_auth] = lambda: None
        self.client = TestClient(app)
        self.project = self.mgr.projects.create("Alpha", [str(self.a), str(self.b)])
        self.other = self.mgr.projects.create("Gamma", [str(self.c)])

    # --- создание чата ---
    def test_plain_chat_runs_in_chats_folder(self):
        response = self.client.post("/api/sessions", json={"engine": "claude"})
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertIsNone(data["folder"])
        self.assertIsNone(data["projectId"])
        self.assertEqual(data["cwd"], str(self.data_dir / "chats" / data["id"]))
        self.assertTrue(Path(data["cwd"]).is_dir())
        chat = self.mgr.conversations.get(data["id"])
        self.assertEqual(chat.data["projectId"], None)
        self.assertIsNone(chat.snapshot()["projectId"])

    def test_project_chat_defaults_to_primary_folder(self):
        response = self.client.post("/api/sessions", json={"engine": "codex", "projectId": self.project["id"]})
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data["projectId"], self.project["id"])
        self.assertEqual(data["folder"], str(self.a))
        # Явная другая папка проекта тоже принимается.
        response = self.client.post("/api/sessions", json={"engine": "claude", "projectId": self.project["id"], "cwd": str(self.b)})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["folder"], str(self.b))
        # Папка чужого проекта — ошибка.
        response = self.client.post("/api/sessions", json={"engine": "claude", "projectId": self.project["id"], "cwd": str(self.c)})
        self.assertEqual(response.status_code, 400)
        self.assertIn("не входит", response.json()["detail"])
        # Неизвестный проект — ошибка.
        self.assertEqual(self.client.post("/api/sessions", json={"engine": "claude", "projectId": "nope"}).status_code, 400)

    def test_chat_with_folder_without_project(self):
        loose = self.projects_root / "loose"
        loose.mkdir()
        response = self.client.post("/api/sessions", json={"engine": "claude", "cwd": str(loose)})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIsNone(data["projectId"])
        self.assertEqual(data["folder"], str(loose))
        # Служебный каталог OMNEX папкой чата не выбрать.
        response = self.client.post("/api/sessions", json={"engine": "claude", "cwd": str(self.data_dir / "chats")})
        self.assertEqual(response.status_code, 400)

    # --- смена папки и проекта до первого сообщения ---
    def test_attach_project_and_switch_folder(self):
        sid = self.client.post("/api/sessions", json={"engine": "claude"}).json()["id"]
        response = self.client.patch(f"/api/sessions/{sid}/folder", json={"projectId": self.project["id"]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["projectId"], self.project["id"])
        self.assertEqual(response.json()["folder"], str(self.a))
        # Переключение на другую папку того же проекта.
        response = self.client.patch(f"/api/sessions/{sid}/folder", json={"cwd": str(self.b)})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["folder"], str(self.b))
        self.assertEqual(response.json()["projectId"], self.project["id"])
        # Папка не из проекта — ошибка, проект остаётся прежним.
        self.assertEqual(self.client.patch(f"/api/sessions/{sid}/folder", json={"cwd": str(self.c)}).status_code, 400)
        # Смена проекта — папка переходит на основную.
        response = self.client.patch(f"/api/sessions/{sid}/folder", json={"projectId": self.other["id"]})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["folder"], str(self.c))
        # Отвязка от проекта: папка задана явно — чат остаётся с папкой.
        response = self.client.patch(f"/api/sessions/{sid}/folder", json={"projectId": None, "cwd": str(self.c)})
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["projectId"])
        self.assertEqual(response.json()["folder"], str(self.c))
        # Отвязка с cwd=None — простой чат в data/chats.
        response = self.client.patch(f"/api/sessions/{sid}/folder", json={"projectId": None, "cwd": None})
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["projectId"])
        self.assertIsNone(response.json()["folder"])
        self.assertEqual(response.json()["cwd"], str(self.data_dir / "chats" / sid))

    def test_folder_can_change_after_first_message_with_live_session(self):
        # Фаза 2: папку и проект можно менять и у непустого чата (подробности — test_live_folder_change).
        sid = self.client.post("/api/sessions", json={"engine": "claude"}).json()["id"]
        chat = self.mgr.conversations.get(sid)
        old_child = chat.data["agents"]["claude"]["sid"]
        chat.items.append({"kind": "user", "id": "u1", "text": "привет"})
        response = self.client.patch(f"/api/sessions/{sid}/folder", json={"cwd": str(self.a)})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["folder"], str(self.a))
        # Claude начинает новую нативную сессию в новой папке, история остаётся в общем чате.
        self.assertNotEqual(chat.data["agents"]["claude"]["sid"], old_child)
        self.assertEqual(chat.data["agents"]["claude"]["cursor"], 0)
        response = self.client.patch(f"/api/sessions/{sid}/folder", json={"cwd": None, "projectId": None})
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["folder"])
        self.assertEqual(response.json()["cwd"], str(self.data_dir / "chats" / sid))

    def test_codex_child_agent_gets_new_folder(self):
        sid = self.client.post("/api/sessions", json={"engine": "codex"}).json()["id"]
        chat = self.mgr.conversations.get(sid)
        codex_sid = chat.data["agents"]["codex"]["sid"]
        self.assertEqual(self.mgr.codex.get(codex_sid)["cwd"], str(self.data_dir / "chats" / sid))
        response = self.client.patch(f"/api/sessions/{sid}/folder", json={"projectId": self.project["id"], "cwd": str(self.b)})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.mgr.codex.get(codex_sid)["cwd"], str(self.b))

    # --- привязка нативных сессий ---
    def test_native_codex_chat_can_be_added_to_project(self):
        legacy = self.projects_root / "legacy"
        legacy.mkdir()
        sid = "legacy-codex"
        self.mgr.codex.save({"id": sid, "cwd": str(legacy), "created": 1, "updated": 1, "thread": None,
                             "items": [{"kind": "user", "id": "u1", "text": "привет"}]})
        response = self.client.patch(f"/api/sessions/{sid}/folder", json={"projectId": self.project["id"]})
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data["projectId"], self.project["id"])
        self.assertEqual(data["folder"], str(self.a))
        self.assertEqual(data["cwd"], str(self.a))
        # Чат стал общим: у него появились папка проекта и прежняя история.
        chat = self.mgr.conversations.get(sid)
        self.assertEqual(chat.data["projectId"], self.project["id"])
        self.assertEqual([item["text"] for item in chat.items if item["kind"] == "user"], ["привет"])
        self.assertEqual(self.mgr.codex.get(sid)["cwd"], str(self.a))

    def test_native_claude_chat_can_be_added_to_project(self):
        legacy = self.projects_root / "legacy"
        legacy.mkdir()
        sid = "native-claude"

        class FakeInfo:
            session_id = sid
            custom_title = "Старый чат"
            summary = None
            first_prompt = None
            cwd = str(legacy)
            last_modified = 1
            created_at = 1
            git_branch = None

        with patch.object(sessinfo, "get_session_info", return_value=FakeInfo()), \
             patch.object(self.mgr, "_load", return_value=([{"kind": "user", "id": "u1", "text": "привет"}], FakeInfo())):
            response = self.client.patch(f"/api/sessions/{sid}/folder", json={"projectId": self.project["id"]})
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data["projectId"], self.project["id"])
        self.assertEqual(data["folder"], str(self.a))
        chat = self.mgr.conversations.get(sid)
        self.assertNotEqual(chat.data["agents"]["claude"]["sid"], sid, "Claude начинает нативную сессию в папке проекта")
        self.assertEqual(chat.data["agents"]["claude"]["cursor"], 0)

    # --- список сессий ---
    def test_sessions_list_has_project_id_and_filter(self):
        plain = self.client.post("/api/sessions", json={"engine": "codex"}).json()["id"]
        in_project = self.client.post("/api/sessions", json={"engine": "codex", "projectId": self.project["id"]}).json()["id"]
        # У чатов пока нет сообщений — добавим по одному, чтобы session_list их показал.
        for sid in (plain, in_project):
            chat = self.mgr.conversations.get(sid)
            chat.items.append({"kind": "user", "id": "u1", "text": "hi"})
        with patch.object(sessinfo, "list_sessions", return_value=[]):
            rows = self.client.get("/api/sessions").json()
            by_id = {row["id"]: row for row in rows}
            self.assertIsNone(by_id[plain]["projectId"])
            self.assertEqual(by_id[in_project]["projectId"], self.project["id"])
            chats_only = self.client.get("/api/sessions", params={"projectId": "null"}).json()
            self.assertEqual({row["id"] for row in chats_only}, {plain})
            project_only = self.client.get("/api/sessions", params={"projectId": self.project["id"]}).json()
            self.assertEqual({row["id"] for row in project_only}, {in_project})

    def test_folder_only_chat_joins_visible_project(self):
        # Так чаты создают проводник, Argus и дополнения.
        data = self.client.post("/api/sessions", json={"engine": "claude", "cwd": str(self.b), "projectId": None}).json()
        self.assertEqual(data["projectId"], self.project["id"])
        self.assertEqual(self.mgr.conversations.get(data["id"]).snapshot()["projectId"], self.project["id"])

        self.mgr.projects.set_hidden(self.other["id"], True)
        hidden = self.client.post("/api/sessions", json={"engine": "claude", "cwd": str(self.c)}).json()
        self.assertIsNone(hidden["projectId"])
        self.mgr.conversations.get(hidden["id"]).items.append({"kind": "user", "id": "u1", "text": "hi"})
        with patch.object(sessinfo, "list_sessions", return_value=[]):
            rows = {row["id"]: row for row in self.client.get("/api/sessions").json()}
        self.assertIsNone(rows[hidden["id"]]["projectId"])

    def test_native_session_gets_project_from_folder(self):
        # Нативные сессии Claude/Codex без projectId в файле определяются по папке.
        class FakeInfo:
            session_id = "native-1"
            custom_title = "Native"
            summary = None
            first_prompt = None
            cwd = str(self.a)
            last_modified = 1
            created_at = 1
            git_branch = None

        with patch.object(sessinfo, "list_sessions", return_value=[FakeInfo()]), \
             patch.object(self.mgr.codex, "list", return_value=[]), \
             patch.object(self.mgr.accounts, "scan_desktop", return_value=None), \
             patch.object(self.scenarios, "session_links", return_value={}), \
             patch.object(self.mgr.agents, "session_children", return_value=set()), \
             patch.object(self.mgr.agents, "subagent_sessions", return_value={}):
            rows = self.client.get("/api/sessions").json()
        self.assertEqual({row["id"]: row["projectId"] for row in rows}["native-1"], self.project["id"])


if __name__ == "__main__":
    unittest.main()
