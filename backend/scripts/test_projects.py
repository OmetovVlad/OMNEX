"""Проекты: хранилище, папки, основная папка, скрытие и проверка путей."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import Config
from app.projects import Projects


class ProjectsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.projects_root = self.root / "Projects"
        self.data_dir = self.root / "data"
        self.a = self.projects_root / "alpha"
        self.b = self.projects_root / "beta"
        self.c = self.projects_root / "gamma"
        for folder in (self.a, self.b, self.c, self.data_dir, self.data_dir / "workspaces" / "x",
                       self.data_dir / "chats" / "x"):
            folder.mkdir(parents=True, exist_ok=True)
        self.cfg = SimpleNamespace(data_dir=self.data_dir, project_roots=(str(self.projects_root),))
        self.cfg.path_allowed = lambda path: Config.path_allowed(self.cfg, path)
        self.changes = []
        self.projects = Projects(self.cfg, on_change=lambda items: self.changes.append(items))

    def tearDown(self):
        self.temp.cleanup()

    def test_create_first_folder_is_primary_and_name_defaults_to_folder(self):
        project = self.projects.create(None, [str(self.a), str(self.b)])
        self.assertEqual(project["name"], "alpha")
        self.assertTrue(project["folders"][0]["primary"])
        self.assertFalse(project["folders"][1]["primary"])
        self.assertEqual(self.projects.primary_of(project["id"]), str(self.a))
        self.assertEqual(self.projects.folders_of(project["id"]), [str(self.a), str(self.b)])
        self.assertEqual(len(self.changes), 1)
        saved = Projects(self.cfg).get(project["id"])
        self.assertEqual([f["path"] for f in saved["folders"]], [str(self.a), str(self.b)])

    def test_name_is_required_or_trimmed(self):
        project = self.projects.create("  Мой   проект  ", [str(self.a)])
        self.assertEqual(project["name"], "Мой проект")
        with self.assertRaisesRegex(ValueError, "название"):
            self.projects.update(project["id"], "   ")
        with self.assertRaisesRegex(ValueError, "Слишком длинное название"):
            self.projects.update(project["id"], "x" * 200)

    def test_folders_can_be_added_removed_and_primary_changed(self):
        project = self.projects.create("Alpha", [str(self.a)])
        pid = project["id"]
        self.projects.add_folder(pid, str(self.b))
        self.assertEqual(len(self.projects.get(pid)["folders"]), 2)
        with self.assertRaisesRegex(ValueError, "уже добавлена"):
            self.projects.add_folder(pid, str(self.b))
        self.projects.set_primary(pid, str(self.b))
        self.assertEqual(self.projects.primary_of(pid), str(self.b))
        self.assertEqual(self.projects.folders_of(pid), [str(self.b), str(self.a)])
        with self.assertRaisesRegex(ValueError, "основную"):
            self.projects.remove_folder(pid, str(self.b))
        self.projects.remove_folder(pid, str(self.a))
        self.assertEqual(self.projects.folders_of(pid), [str(self.b)])
        with self.assertRaisesRegex(ValueError, "хотя бы одна"):
            self.projects.remove_folder(pid, str(self.b))
        with self.assertRaisesRegex(ValueError, "Папки нет"):
            self.projects.remove_folder(pid, str(self.c))

    def test_folder_belongs_to_one_project_only(self):
        first = self.projects.create("Alpha", [str(self.a)])
        self.assertIsNotNone(self.projects.find_by_folder(str(self.a)))
        self.assertEqual(self.projects.find_by_folder(str(self.a))["id"], first["id"])
        self.assertIsNone(self.projects.find_by_folder(str(self.b)))
        with self.assertRaisesRegex(ValueError, "уже в проекте «Alpha»"):
            self.projects.create("Beta", [str(self.b), str(self.a)])
        second = self.projects.create("Gamma", [str(self.c)])
        with self.assertRaisesRegex(ValueError, "уже в проекте «Gamma»"):
            self.projects.add_folder(first["id"], str(self.c))
        # Та же папка в другом регистре/через «..» — это та же папка.
        with self.assertRaisesRegex(ValueError, "уже"):
            self.projects.add_folder(second["id"], str(self.c / ".." / "gamma"))

    def test_duplicate_folder_inside_one_project_is_collapsed(self):
        project = self.projects.create("Alpha", [str(self.a), str(self.a / ".")])
        self.assertEqual(len(project["folders"]), 1)

    def test_paths_are_validated(self):
        inside = self.data_dir / "workspaces" / "x"
        with self.assertRaisesRegex(ValueError, "абсолютный"):
            self.projects.create("X", ["relative/path"])
        with self.assertRaisesRegex(ValueError, "не разрешена"):
            self.projects.create("X", [str(self.root / "elsewhere")])
        with self.assertRaisesRegex(ValueError, "не найдена"):
            self.projects.create("X", [str(self.projects_root / "missing")])
        with self.assertRaisesRegex(ValueError, "не папка"):
            (self.projects_root / "file.txt").write_text("x", encoding="utf-8")
            self.projects.create("X", [str(self.projects_root / "file.txt")])
        with self.assertRaisesRegex(ValueError, "служебная"):
            self.projects.create("X", [str(inside)])
        with self.assertRaisesRegex(ValueError, "не разрешена|служебная"):
            self.projects.create("X", [str(self.data_dir)])
        with self.assertRaisesRegex(ValueError, "хотя бы одна"):
            self.projects.create("X", [])
        with self.assertRaisesRegex(ValueError, "Слишком длинный"):
            self.projects.create("X", ["/" + "a" * 5000])

    def test_hidden_projects_keep_time_and_can_be_restored(self):
        project = self.projects.create("Alpha", [str(self.a)])
        pid = project["id"]
        hidden = self.projects.set_hidden(pid, True)
        self.assertTrue(hidden["hidden"])
        self.assertIsInstance(hidden["hiddenAt"], int)
        with self.assertRaisesRegex(ValueError, "Неверное время"):
            self.projects.set_hidden(pid, True, at=10**16)
        restored = self.projects.set_hidden(pid, False)
        self.assertFalse(restored["hidden"])
        self.assertIsNone(restored["hiddenAt"])

    def test_delete_removes_project_but_not_folders(self):
        project = self.projects.create("Alpha", [str(self.a)])
        self.assertTrue(self.projects.delete(project["id"]))
        self.assertFalse(self.projects.delete(project["id"]))
        self.assertEqual(self.projects.public(), [])
        self.assertTrue(self.a.is_dir())
        # После удаления папку можно забрать в другой проект.
        other = self.projects.create("Beta", [str(self.a)])
        self.assertEqual(other["name"], "Beta")

    def test_unknown_project_raises(self):
        with self.assertRaisesRegex(ValueError, "не найден"):
            self.projects.update("nope", "Name")
        with self.assertRaisesRegex(ValueError, "не найден"):
            self.projects.add_folder("nope", str(self.a))
        with self.assertRaisesRegex(ValueError, "не найден"):
            self.projects.set_primary("nope", str(self.a))
        with self.assertRaisesRegex(ValueError, "не найден"):
            self.projects.set_hidden("nope", True)
        self.assertEqual(self.projects.folders_of("nope"), [])
        self.assertIsNone(self.projects.primary_of("nope"))

    def test_broken_file_is_ignored_and_primary_is_repaired_on_load(self):
        path = self.data_dir / "projects.json"
        path.write_text("{не json", encoding="utf-8")
        self.assertEqual(Projects(self.cfg).public(), [])
        folders = [{"path": str(self.a)}, {"path": str(self.b), "primary": True}, {"path": str(self.c), "primary": True}]
        path.write_text(json.dumps({"version": 1, "projects": [{"id": "p1", "name": "Alpha", "folders": folders}]}),
                        encoding="utf-8")
        loaded = Projects(self.cfg).get("p1")
        self.assertEqual(sum(1 for f in loaded["folders"] if f["primary"]), 1)
        self.assertEqual(self.projects_primary(loaded), str(self.b))

    @staticmethod
    def projects_primary(project):
        return next(f["path"] for f in project["folders"] if f["primary"])

    def test_manager_exposes_projects(self):
        from app.runner import Manager
        from unittest.mock import patch
        with patch("app.runner.sessinfo.get_session_info", return_value=None):
            mgr = Manager(self.cfg)
        self.assertIsInstance(mgr.projects, Projects)
        project = mgr.projects.create("Alpha", [str(self.a)])
        self.assertEqual(mgr.projects.folders_of(project["id"]), [str(self.a)])


if __name__ == "__main__":
    unittest.main()
