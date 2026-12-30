import asyncio
import tempfile
import unittest
from pathlib import Path

from app.core.exceptions import InvalidInput
from pydantic import ValidationError

from app.repositories import preferences as ui_prefs
from app.services.preferences import PreferenceService
from app.api.router.v1.preferences import write, Changes


class UiPrefsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.sent = []
        self.service = PreferenceService(ui_prefs.PreferenceRepository(Path(self.tmp.name)), self.sent.append)

    def write(self, values, origin="tab"):
        return asyncio.run(write(self.service, Changes(values=values, origin=origin)))

    def test_changes_persist_and_reach_other_devices(self):
        self.assertEqual(self.write({"appearance:v1": '{"width":"full"}', "theme-mode": "dark"}), {"changed": ["appearance:v1", "theme-mode"]})
        self.assertEqual(self.sent, [{"type": "ui_prefs", "values": {"appearance:v1": '{"width":"full"}', "theme-mode": "dark"}, "origin": "tab"}])
        # тот же набор ещё раз — ничего не меняется и никому не рассылается
        self.assertEqual(self.write({"theme-mode": "dark"}), {"changed": []})
        self.assertEqual(len(self.sent), 1)
        # сброс — None, он тоже сохраняется: другие устройства сбросят свою копию, а не вернут её
        self.write({"theme-mode": None})
        reloaded = ui_prefs.PreferenceRepository(Path(self.tmp.name))
        self.assertEqual(reloaded.public(), {"appearance:v1": '{"width":"full"}', "theme-mode": None})

    def test_rejects_bad_keys_and_oversize_values(self):
        for values in ({"../x": "1"}, {"": "1"}, {"a" * 65: "1"}, {"big": "x" * (ui_prefs.MAX_VALUE + 1)}):
            with self.subTest(key=next(iter(values))[:10]), self.assertRaises(InvalidInput):
                self.write(values)
        with self.assertRaises(ValidationError):  # FastAPI ответит 422 ещё до записи
            self.write({f"k{i}": "1" for i in range(ui_prefs.MAX_KEYS + 1)})
        self.assertEqual(self.service.public(), {})
        self.assertEqual(self.sent, [])

    def test_broken_file_is_ignored(self):
        (Path(self.tmp.name) / "ui-prefs.json").write_text('{"ok": "1", "bad key": "2", "num": 3}', "utf-8")
        self.assertEqual(ui_prefs.PreferenceRepository(Path(self.tmp.name)).public(), {"ok": "1"})


if __name__ == "__main__":
    unittest.main()
