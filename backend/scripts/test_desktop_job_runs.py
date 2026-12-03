"""Связь сессий запусков с заданиями Claude Desktop; без Desktop и без вызова моделей."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.desktop_tasks import DesktopTasks


class DesktopJobRunsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.index = self.root / "sessions" / "scheduled-tasks.json"
        self.index.parent.mkdir()
        self.index.write_text(json.dumps({"scheduledTasks": [
            {"id": "daily-logs", "displayName": "Логи", "enabled": True, "cronExpression": "0 9 * * *"},
        ]}), "utf-8")
        cfg = SimpleNamespace(data_dir=self.root, path_allowed=lambda p: True)
        self.mgr = SimpleNamespace(publish_all=Mock())
        self.tasks = DesktopTasks(cfg, self.mgr)
        self.tasks.task_dir = self.root / "scheduled-tasks"  # delete() не должен трогать настоящие задания
        patcher = patch.object(DesktopTasks, "index_path", return_value=self.index)
        patcher.start()
        self.addCleanup(patcher.stop)
        # Перезапуск Desktop есть только на Windows; связь запусков с заданиями от ОС не зависит.
        windows = patch.object(DesktopTasks, "_require_windows")
        windows.start()
        self.addCleanup(windows.stop)

    def desktop_session(self, sid, task_id, created):
        meta = {"cliSessionId": sid, "createdAt": created, "title": "Утренний запуск", "scheduledTaskId": task_id}
        (self.index.parent / f"local_{sid}.json").write_text(json.dumps(meta), "utf-8")

    def test_webapp_and_desktop_runs_are_linked_without_duplicates(self):
        self.tasks.record_run("daily-logs", "webapp-run")
        self.desktop_session("desktop-run", "daily-logs", 2_000_000_000_000)
        self.desktop_session("other", "unknown-task", 2_000_000_000_000)
        link = {"id": "daily-logs", "engine": "claude", "name": "Логи"}
        self.assertEqual(self.tasks.run_links(), {"webapp-run": link, "desktop-run": link})
        runs = self.tasks.list()["tasks"][0]["runs"]
        self.assertEqual([r["sid"] for r in runs], ["desktop-run", "webapp-run"])
        # Desktop тоже записал метаданные запуска из WebApp — в истории он один
        self.desktop_session("webapp-run", "daily-logs", 1_000_000_000_000)
        self.assertEqual(sorted(r["sid"] for r in self.tasks.list()["tasks"][0]["runs"]), ["desktop-run", "webapp-run"])
        self.mgr.publish_all.assert_called_with({"type": "jobs_changed"})

    def test_deleted_task_releases_its_runs(self):
        self.tasks.record_run("daily-logs", "webapp-run")
        index = json.loads(self.index.read_text("utf-8"))
        with patch.object(DesktopTasks, "_queue", lambda _, fn: fn(index)):
            self.tasks.delete("daily-logs")
        self.index.write_text(json.dumps(index), "utf-8")
        self.assertEqual(self.tasks.run_links(), {})
        self.assertEqual(json.loads((self.root / "claude-job-runs.json").read_text("utf-8")), {})


if __name__ == "__main__":
    unittest.main()
