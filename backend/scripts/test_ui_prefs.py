import asyncio
import tempfile
import unittest
from pathlib import Path

from fastapi import HTTPException
from pydantic import ValidationError

from app import ui_prefs


class UiPrefsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.sent = []
        ui_prefs.configure(Path(self.tmp.name), self.sent.append)

    def write(self, values, origin="tab"):
        return asyncio.run(ui_prefs.write(ui_prefs.Changes(values=values, origin=origin)))

    def test_changes_persist_and_reach_other_devices(self):
        self.assertEqual(self.write({"appearance:v1": '{"width":"full"}', "theme-mode": "dark"}), {"changed": ["appearance:v1", "theme-mode"]})
        self.assertEqual(self.sent, [{"type": "ui_prefs", "values": {"appearance:v1": '{"width":"full"}', "theme-mode": "dark"}, "origin": "tab"}])
        # тот же набор ещё раз — ничего не меняется и никому не рассылается
        self.assertEqual(self.write({"theme-mode": "dark"}), {"changed": []})
        self.assertEqual(len(self.sent), 1)
        # сброс — None, он тоже сохраняется: другие устройства сбросят свою копию, а не вернут её
        self.write({"theme-mode": None})
        reloaded = ui_prefs.UiPrefs(Path(self.tmp.name))
        self.assertEqual(reloaded.public(), {"appearance:v1": '{"width":"full"}', "theme-mode": None})

    def test_rejects_bad_keys_and_oversize_values(self):
        for values in ({"../x": "1"}, {"": "1"}, {"a" * 65: "1"}, {"big": "x" * (ui_prefs.MAX_VALUE + 1)}):
            with self.subTest(key=next(iter(values))[:10]), self.assertRaises(HTTPException) as error:
                self.write(values)
            self.assertEqual(error.exception.status_code, 400)
        with self.assertRaises(ValidationError):  # FastAPI ответит 422 ещё до записи
            self.write({f"k{i}": "1" for i in range(ui_prefs.MAX_KEYS + 1)})
        self.assertEqual(ui_prefs.public(), {})
        self.assertEqual(self.sent, [])

    def test_broken_file_is_ignored(self):
        (Path(self.tmp.name) / "ui-prefs.json").write_text('{"ok": "1", "bad key": "2", "num": 3}', "utf-8")
        self.assertEqual(ui_prefs.UiPrefs(Path(self.tmp.name)).public(), {"ok": "1"})


if __name__ == "__main__":
    unittest.main()
