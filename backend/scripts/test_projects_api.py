"""HTTP API проектов: CRUD, папки, основная папка, скрытие, удаление и отвязка чатов."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

# `from app import main` ниже не должен трогать рабочие данные.
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="projects-api-data-"))

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient
from app import main
from app.config import Config
from app.runner import Manager


class ProjectsApiTests(unittest.TestCase):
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

    def create(self, folders=None, name=None):
        response = self.client.post("/api/projects", json={"name": name, "folders": folders or [str(self.a)]})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_list_and_create(self):
        self.assertEqual(self.client.get("/api/projects").json(), [])
        project = self.create([str(self.a), str(self.b)])
        self.assertEqual(project["name"], "alpha")
        self.assertEqual([f["path"] for f in project["folders"]], [str(self.a), str(self.b)])
        self.assertTrue(project["folders"][0]["primary"])
        listed = self.client.get("/api/projects").json()
        self.assertEqual([p["id"] for p in listed], [project["id"]])
        # Та же папка во втором проекте — ошибка.
        response = self.client.post("/api/projects", json={"name": "Beta", "folders": [str(self.b)]})
        self.assertEqual(response.status_code, 400)
        self.assertIn("уже в проекте", response.json()["detail"])
        # Некорректный путь — 400.
        response = self.client.post("/api/projects", json={"name": "Bad", "folders": [str(self.root / "outside")]})
        self.assertEqual(response.status_code, 400)

    def test_rename_and_unknown_project(self):
        project = self.create()
        response = self.client.patch(f"/api/projects/{project['id']}", json={"name": "Новое имя"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["name"], "Новое имя")
        self.assertEqual(self.client.patch("/api/projects/nope", json={"name": "X"}).status_code, 400)
        self.assertEqual(self.client.delete("/api/projects/nope").status_code, 404)

    def test_folders_add_primary_remove(self):
        project = self.create()
        pid = project["id"]
        response = self.client.post(f"/api/projects/{pid}/folders", json={"path": str(self.b)})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()["folders"]), 2)
        self.assertEqual(self.client.post(f"/api/projects/{pid}/folders", json={"path": str(self.b)}).status_code, 400)
        # Нельзя убрать основную папку.
        response = self.client.delete(f"/api/projects/{pid}/folders", params={"path": str(self.a)})
        self.assertEqual(response.status_code, 400)
        # Назначаем основную — теперь старую можно убрать.
        response = self.client.post(f"/api/projects/{pid}/primary", json={"path": str(self.b)})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(next(f for f in response.json()["folders"] if f["path"] == str(self.b))["primary"])
        response = self.client.delete(f"/api/projects/{pid}/folders", params={"path": str(self.a)})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([f["path"] for f in response.json()["folders"]], [str(self.b)])
        # Последнюю папку убрать нельзя.
        self.assertEqual(self.client.delete(f"/api/projects/{pid}/folders", params={"path": str(self.b)}).status_code, 400)

    def test_folder_with_chats_cannot_be_removed(self):
        project = self.create([str(self.a), str(self.b)])
        chat = self.mgr.conversations.create("chat-b", str(self.b), "claude")
        chat.data["projectId"] = project["id"]
        chat.save()
        response = self.client.delete(f"/api/projects/{project['id']}/folders", params={"path": str(self.b)})
        self.assertEqual(response.status_code, 409)
        # Чат на основной папке тоже защищает её от удаления.
        other = self.mgr.conversations.create("chat-a", str(self.a), "claude")
        response = self.client.delete(f"/api/projects/{project['id']}/folders", params={"path": str(self.a)})
        self.assertEqual(response.status_code, 400)

    def test_hidden_toggle(self):
        project = self.create()
        response = self.client.post(f"/api/projects/{project['id']}/hidden", json={"hidden": True})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["hidden"])
        self.assertIsInstance(response.json()["hiddenAt"], int)
        self.assertEqual(self.client.post(f"/api/projects/{project['id']}/hidden", json={"hidden": True, "at": 10**16}).status_code, 400)
        response = self.client.post(f"/api/projects/{project['id']}/hidden", json={"hidden": False})
        self.assertFalse(response.json()["hidden"])
        self.assertIsNone(response.json()["hiddenAt"])

    def test_delete_project_keeps_folders_and_detaches_chats(self):
        project = self.create([str(self.a), str(self.b)])
        chat = self.mgr.conversations.create("chat-a", str(self.a), "claude")
        chat.data["projectId"] = project["id"]
        chat.save()
        codex_file = self.data_dir / "codex" / "x-a.json"
        codex_file.parent.mkdir(parents=True, exist_ok=True)
        codex_file.write_text('{"id": "x-a", "cwd": "%s", "projectId": "%s", "items": []}' % (self.a, project["id"]),
                              encoding="utf-8")
        response = self.client.delete(f"/api/projects/{project['id']}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get("/api/projects").json(), [])
        self.assertTrue(self.a.is_dir() and self.b.is_dir())
        self.assertIsNone(chat.data["projectId"])
        self.assertEqual(chat.data["folder"], str(self.a))
        self.assertIsNone(self.mgr.conversations.get("chat-a").data["projectId"])
        import json
        self.assertIsNone(json.loads(codex_file.read_text("utf-8"))["projectId"])

    def test_known_folders_scan(self):
        response = self.client.get("/api/projects/known-folders")
        self.assertEqual(response.status_code, 200)
        paths = {row["path"] for row in response.json()}
        self.assertIn(str(self.projects_root), paths)
        self.assertIn(str(self.a), paths)
        self.assertIn(str(self.b), paths)

    def test_projects_changed_event_is_sent(self):
        published = []
        self.mgr.publish_all = lambda msg: published.append(msg)
        self.cfg_original = main.mgr.projects.on_change
        main.mgr.projects.on_change = lambda items: published.append({"type": "projects_changed", "items": items})
        self.addCleanup(lambda: setattr(main.mgr.projects, "on_change", self.cfg_original))
        self.create()
        self.assertTrue(any(msg["type"] == "projects_changed" and len(msg["items"]) == 1 for msg in published))


if __name__ == "__main__":
    unittest.main()
