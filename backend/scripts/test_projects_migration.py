"""Миграция данных: папки → проекты, projectId чатам, workspaces → chats, транскрипты Claude."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import Config
from app.projects import Projects
from app import projects_migrate
from app.projects_migrate import migrate, needs_migration
from app.runner import Manager

try:
    from claude_agent_sdk._internal.sessions import _sanitize_path
except ImportError:  # pragma: no cover
    _sanitize_path = None


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def read_json(path: Path):
    return json.loads(path.read_text("utf-8"))


MESSAGE = {"kind": "user", "id": "u1", "text": "привет"}


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.projects_root = self.root / "Projects"
        self.data_dir = self.root / "data"
        self.alpha = self.projects_root / "alpha"
        self.beta = self.projects_root / "beta"
        self.sid_simple = "11111111-1111-1111-1111-111111111111"
        self.workspace = self.data_dir / "workspaces" / self.sid_simple
        for folder in (self.alpha, self.beta, self.workspace):
            folder.mkdir(parents=True, exist_ok=True)
        (self.workspace / "note.txt").write_text("inside workspace", encoding="utf-8")
        self.cfg = SimpleNamespace(data_dir=self.data_dir, project_roots=(str(self.projects_root),))
        self.cfg.path_allowed = lambda path: Config.path_allowed(self.cfg, path)
        # Разговоры: в папке, простой чат и старый без поля folder.
        write_json(self.data_dir / "conversations" / "c-alpha.json",
                   {"id": "c-alpha", "cwd": str(self.alpha), "folder": str(self.alpha), "items": [MESSAGE]})
        write_json(self.data_dir / "conversations" / f"{self.sid_simple}.json",
                   {"id": self.sid_simple, "cwd": str(self.workspace), "folder": None, "items": [MESSAGE]})
        write_json(self.data_dir / "conversations" / "c-legacy.json",
                   {"id": "c-legacy", "cwd": str(self.beta), "items": [MESSAGE]})
        write_json(self.data_dir / "codex" / "x-alpha.json",
                   {"id": "x-alpha", "cwd": str(self.alpha), "items": [MESSAGE]})
        write_json(self.data_dir / "codex" / "x-simple.json",
                   {"id": "x-simple", "cwd": str(self.workspace), "items": [MESSAGE]})
        write_json(self.data_dir / "api_sessions" / "a-alpha.json",
                   {"id": "a-alpha", "cwd": str(self.alpha), "messages": []})
        write_json(self.data_dir / "hidden-projects.json",
                   [{"path": str(self.beta), "at": 1766000000000}, {"path": None, "at": 1766000000001}])
        self.claude_projects = self.root / "claude-projects"
        self.old_transcript = self.claude_projects / _sanitize_path(str(self.workspace))
        (self.old_transcript / self.sid_simple / "subagents").mkdir(parents=True)
        (self.old_transcript / f"{self.sid_simple}.jsonl").write_text("{}\n", encoding="utf-8")
        (self.old_transcript / self.sid_simple / "subagents" / "agent-1.jsonl").write_text("{}\n", encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def run_migration(self):
        if _sanitize_path is None:
            self.skipTest("claude_agent_sdk недоступен")
        self.assertTrue(needs_migration(self.cfg))
        result = migrate(self.cfg, claude_projects_dirs=[self.claude_projects])
        self.assertTrue(result["migrated"])
        return result

    def test_folders_become_projects_and_chats_get_project_id(self):
        result = self.run_migration()
        self.assertEqual(result["projects"], 2)
        self.assertFalse(needs_migration(self.cfg))
        projects = Projects(self.cfg)
        names = sorted(p["name"] for p in projects.public())
        self.assertEqual(names, ["alpha", "beta"])
        beta = next(p for p in projects.public() if p["name"] == "beta")
        self.assertTrue(beta["hidden"])
        self.assertEqual(beta["hiddenAt"], 1766000000000)
        self.assertEqual(len(projects.folders_of(beta["id"])), 1)
        self.assertEqual(projects.primary_of(beta["id"]), str(self.beta))
        self.assertEqual(read_json(self.data_dir / "conversations" / "c-alpha.json")["projectId"],
                         projects.find_by_folder(str(self.alpha))["id"])
        self.assertEqual(read_json(self.data_dir / "codex" / "x-alpha.json")["projectId"],
                         projects.find_by_folder(str(self.alpha))["id"])
        self.assertEqual(read_json(self.data_dir / "api_sessions" / "a-alpha.json")["projectId"],
                         projects.find_by_folder(str(self.alpha))["id"])
        # Старый чат без поля folder получил папку и проект.
        legacy = read_json(self.data_dir / "conversations" / "c-legacy.json")
        self.assertEqual(legacy["folder"], str(self.beta))
        self.assertEqual(legacy["projectId"], beta["id"])
        # Старый список скрытых проектов не удаляется — только копируется в проекты;
        # запись «Без папки» (path: null) ни на какой проект не влияет.
        self.assertEqual(len(read_json(self.data_dir / "hidden-projects.json")), 2)

    def test_simple_chats_move_to_chats_and_claude_transcript_follows(self):
        self.run_migration()
        chats_dir = self.data_dir / "chats" / self.sid_simple
        self.assertTrue(chats_dir.is_dir())
        self.assertFalse(self.workspace.exists())
        self.assertTrue((chats_dir / "note.txt").is_file())
        for kind, name in (("conversations", f"{self.sid_simple}.json"), ("codex", "x-simple.json")):
            data = read_json(self.data_dir / kind / name)
            self.assertEqual(data["cwd"], str(chats_dir))
        simple = read_json(self.data_dir / "conversations" / f"{self.sid_simple}.json")
        self.assertIsNone(simple["folder"])
        self.assertNotIn("projectId", simple)
        # Транскрипт Claude переехал в каталог новой папки, старый каталог убран.
        new_transcript = self.claude_projects / _sanitize_path(str(chats_dir))
        self.assertTrue((new_transcript / f"{self.sid_simple}.jsonl").is_file())
        self.assertTrue((new_transcript / self.sid_simple / "subagents" / "agent-1.jsonl").is_file())
        self.assertFalse(self.old_transcript.exists())
        # Простые чаты остались доступны движкам.
        self.assertTrue(self.cfg.path_allowed(str(chats_dir)))

    def test_transcript_follows_when_native_session_id_differs_from_chat_id(self):
        # У общего чата нативная сессия Claude имеет собственный id (см. Conversation.ensure_agent).
        native = "22222222-2222-2222-2222-222222222222"
        path = self.data_dir / "conversations" / f"{self.sid_simple}.json"
        write_json(path, {**read_json(path), "agents": {"claude": {"sid": native, "cursor": 0, "seen_users": []}}})
        (self.old_transcript / f"{native}.jsonl").write_text("{}\n", encoding="utf-8")
        self.run_migration()
        moved = self.claude_projects / _sanitize_path(str(self.data_dir / "chats" / self.sid_simple))
        self.assertTrue((moved / f"{native}.jsonl").is_file())
        self.assertFalse(self.old_transcript.exists())

    def test_session_continues_in_new_folder_when_transcript_names_the_old_one(self):
        self.run_migration()
        new = str(self.data_dir / "chats" / self.sid_simple)
        # в самом транскрипте осталась папка до переезда — запускать движок в ней нельзя
        self.assertEqual(Manager._session_cwd(SimpleNamespace(cwd=str(self.workspace)), new), new)
        # существующая папка сессии по-прежнему важнее переданной
        self.assertEqual(Manager._session_cwd(SimpleNamespace(cwd=str(self.alpha)), new), str(self.alpha))
        self.assertEqual(Manager._session_cwd(None, new), new)

    def test_interrupted_migration_is_finished_on_next_start(self):
        extra = "33333333-3333-3333-3333-333333333333"
        workspace = self.data_dir / "workspaces" / extra
        workspace.mkdir()
        write_json(self.data_dir / "conversations" / f"{extra}.json",
                   {"id": extra, "cwd": str(workspace), "folder": None, "items": [MESSAGE]})
        real = projects_migrate.save_json

        def locked(path, data):
            if Path(path).name == f"{self.sid_simple}.json":
                raise PermissionError("файл занят")
            real(path, data)

        with patch.object(projects_migrate, "save_json", locked):
            first = self.run_migration()
        self.assertEqual(first["failed"], 1)
        # один занятый файл не мешает остальным, а переход остаётся незаконченным
        self.assertEqual(read_json(self.data_dir / "conversations" / f"{extra}.json")["cwd"],
                         str(self.data_dir / "chats" / extra))
        self.assertTrue(needs_migration(self.cfg))
        second = self.run_migration()
        self.assertEqual(second["failed"], 0)
        self.assertEqual(read_json(self.data_dir / "conversations" / f"{self.sid_simple}.json")["cwd"],
                         str(self.data_dir / "chats" / self.sid_simple))
        self.assertFalse(needs_migration(self.cfg))
        self.assertEqual(sorted(p["name"] for p in Projects(self.cfg).public()), ["alpha", "beta"])

    def test_empty_data_is_migrated_once(self):
        for file in self.data_dir.glob("*/*.json"):
            file.unlink()
        self.run_migration()
        self.assertFalse(needs_migration(self.cfg))
        self.assertEqual(Projects(self.cfg).public(), [])

    def test_second_run_is_noop_and_chat_files_with_project_id_are_kept(self):
        first = self.run_migration()
        before = {kind: read_json(p) for kind, p in
                  (("c", self.data_dir / "conversations" / "c-alpha.json"),
                   ("x", self.data_dir / "codex" / "x-alpha.json"))}
        self.assertFalse(needs_migration(self.cfg))
        second = migrate(self.cfg, claude_projects_dirs=[self.claude_projects])
        self.assertEqual(second, {"migrated": False})
        for kind, path in (("c", self.data_dir / "conversations" / "c-alpha.json"),
                           ("x", self.data_dir / "codex" / "x-alpha.json")):
            self.assertEqual(read_json(path), before[kind])
        self.assertEqual(len(Projects(self.cfg).public()), first["projects"])

    def test_folder_outside_roots_or_missing_is_skipped(self):
        outside = self.root / "elsewhere"
        outside.mkdir()
        write_json(self.data_dir / "conversations" / "c-outside.json",
                   {"id": "c-outside", "cwd": str(outside), "folder": str(outside), "items": [MESSAGE]})
        write_json(self.data_dir / "conversations" / "c-missing.json",
                   {"id": "c-missing", "cwd": str(self.projects_root / "gone"), "folder": str(self.projects_root / "gone")})
        self.run_migration()
        names = sorted(p["name"] for p in Projects(self.cfg).public())
        self.assertEqual(names, ["alpha", "beta"])
        self.assertNotIn("projectId", read_json(self.data_dir / "conversations" / "c-outside.json"))
        self.assertNotIn("projectId", read_json(self.data_dir / "conversations" / "c-missing.json"))

    def test_container_folder_is_not_a_project(self):
        # Папка с другими проектами внутри — каталог проектов, а не проект: чаты в ней остаются с папкой.
        container = self.projects_root / "container"
        nested = container / "nested"
        nested.mkdir(parents=True)
        write_json(self.data_dir / "conversations" / "c-container.json",
                   {"id": "c-container", "cwd": str(container), "folder": str(container), "items": [MESSAGE]})
        write_json(self.data_dir / "conversations" / "c-nested.json",
                   {"id": "c-nested", "cwd": str(nested), "folder": str(nested), "items": [MESSAGE]})
        self.run_migration()
        projects = Projects(self.cfg)
        names = sorted(p["name"] for p in projects.public())
        self.assertEqual(names, ["alpha", "beta", "nested"])
        self.assertIsNone(projects.find_by_folder(str(container)))
        chat = read_json(self.data_dir / "conversations" / "c-container.json")
        self.assertEqual(chat["folder"], str(container))
        self.assertNotIn("projectId", chat)
        self.assertEqual(read_json(self.data_dir / "conversations" / "c-nested.json")["projectId"],
                         projects.find_by_folder(str(nested))["id"])

    def test_git_repository_with_nested_chat_folder_is_a_project(self):
        # Чат в подпапке (docs) не превращает сам репозиторий в каталог проектов.
        repo, worktree = self.projects_root / "repo", self.projects_root / "worktree"
        for folder in (repo, worktree):
            (folder / "docs").mkdir(parents=True)
            for name, path in ((folder.name, folder), (f"{folder.name}-docs", folder / "docs")):
                write_json(self.data_dir / "conversations" / f"c-{name}.json",
                           {"id": f"c-{name}", "cwd": str(path), "folder": str(path), "items": [MESSAGE]})
        (repo / ".git").mkdir()
        (worktree / ".git").write_text("gitdir: elsewhere", encoding="utf-8")
        # общая папка над ними — без репозитория, она по-прежнему контейнер
        write_json(self.data_dir / "conversations" / "c-root.json",
                   {"id": "c-root", "cwd": str(self.projects_root), "folder": str(self.projects_root), "items": [MESSAGE]})
        self.run_migration()
        projects = Projects(self.cfg)
        for folder in (repo, worktree):
            for name, path in ((folder.name, folder), (f"{folder.name}-docs", folder / "docs")):
                self.assertEqual(read_json(self.data_dir / "conversations" / f"c-{name}.json")["projectId"],
                                 projects.find_by_folder(str(path))["id"])
        self.assertIsNone(projects.find_by_folder(str(self.projects_root)))
        self.assertNotIn("projectId", read_json(self.data_dir / "conversations" / "c-root.json"))

    def test_empty_chat_does_not_create_project(self):
        # Чат открыли в папке, но ничего не написали: проект из него не нужен, а в чужой он попадает.
        unused = self.root / "Projects" / "unused"
        unused.mkdir(parents=True)
        for name, folder in (("c-unused", unused), ("c-alpha-empty", self.alpha)):
            write_json(self.data_dir / "conversations" / f"{name}.json",
                       {"id": name, "cwd": str(folder), "folder": str(folder), "items": []})
        self.run_migration()
        projects = Projects(self.cfg)
        self.assertIsNone(projects.find_by_folder(str(unused)))
        self.assertEqual(read_json(self.data_dir / "conversations" / "c-alpha-empty.json")["projectId"],
                         projects.find_by_folder(str(self.alpha))["id"])

    def test_same_folder_names_get_distinct_project_names(self):
        other = self.projects_root / "group"
        duplicate = other / "alpha"
        duplicate.mkdir(parents=True)
        write_json(self.data_dir / "conversations" / "c-duplicate.json",
                   {"id": "c-duplicate", "cwd": str(duplicate), "folder": str(duplicate)})
        self.run_migration()
        names = sorted(p["name"] for p in Projects(self.cfg).public())
        self.assertEqual(names, ["alpha", "alpha (group)", "beta"])

    def test_corrupted_chat_file_does_not_break_migration(self):
        (self.data_dir / "conversations" / "broken.json").write_text("{not json", encoding="utf-8")
        self.run_migration()
        self.assertEqual(len(Projects(self.cfg).public()), 2)


if __name__ == "__main__":
    unittest.main()
