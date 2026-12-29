"""Платформенные части: закрытие дерева процессов, терминал через pty, поиск браузера, PROJECT_ROOTS.

    python -m unittest scripts.test_platform
"""

import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import config  # noqa: E402
from app.accounts import kill_process  # noqa: E402
from app.browser_desktop import installed_browser  # noqa: E402

# Родитель запускает внука и печатает его PID, затем ждёт: после kill_process не должно остаться обоих.
TREE = ("import subprocess, sys, time;"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']);"
        "print(child.pid, flush=True); time.sleep(60)")


def wait_gone(pid: int, timeout: float = 5) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if psutil.Process(pid).status() == psutil.STATUS_ZOMBIE:
                return True
        except psutil.NoSuchProcess:
            return True
        time.sleep(.05)
    return False


class KillTreeTests(unittest.TestCase):
    def test_kills_parent_and_grandchild(self):
        proc = subprocess.Popen([sys.executable, "-c", TREE], stdout=subprocess.PIPE, text=True)
        grandchild = int(proc.stdout.readline())
        child = psutil.Process(grandchild)

        def cleanup():
            try:
                child.kill()
            except psutil.NoSuchProcess:
                pass  # The OS may have reaped the process since wait_gone().

        self.addCleanup(cleanup)
        kill_process(proc.pid)
        proc.wait(5)
        proc.stdout.close()
        self.assertTrue(wait_gone(grandchild), "внук пережил kill_process")

    def test_missing_process_is_ignored(self):
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        proc.wait()
        kill_process(proc.pid)


class ConfigTests(unittest.TestCase):
    def test_project_roots_expand_home_and_default(self):
        with patch.dict(os.environ, {"PROJECT_ROOTS": "~/code, *"}):
            self.assertEqual(config._roots(), (os.path.expanduser("~/code"), "*"))
        with patch.dict(os.environ, {"PROJECT_ROOTS": ""}):
            self.assertEqual(config._roots(), (str(Path.home() / "Projects"),))


class BrowserTests(unittest.TestCase):
    def test_lookup_returns_existing_file_or_none(self):
        for channel in ("msedge", "chrome", "chromium", "unknown"):
            path = installed_browser(channel)
            self.assertTrue(path is None or path.is_file(), (channel, path))


@unittest.skipIf(os.name == "nt", "pty есть только на macOS и Linux")
class PosixShellTests(unittest.TestCase):
    def read_until(self, shell, needle: str, timeout: float = 10) -> str:
        """Копит вывод между вызовами; возвращает его до конца найденной строки и убирает из буфера."""
        self.buffer = getattr(self, "buffer", "")
        end = time.monotonic() + timeout
        while needle not in self.buffer:
            if time.monotonic() > end:
                self.fail(f"не дождались {needle!r}, вывод: {self.buffer[-500:]!r}")
            self.buffer += shell.read()
            time.sleep(.05)
        cut = self.buffer.index(needle) + len(needle)
        output, self.buffer = self.buffer[:cut], self.buffer[cut:]
        return output

    def test_io_resize_cwd_and_cleanup(self):
        from app.terminal import PosixShell

        with tempfile.TemporaryDirectory(prefix="Папка с пробелами ") as folder:
            with patch.dict(os.environ, {"SHELL": "/bin/sh", "SECRET_KEY": "must-not-leak"}):
                shell = PosixShell(Path(folder), 100, 30)
            self.addCleanup(lambda: shell.alive() and shell.close())
            self.assertEqual(shell.name, "sh")
            shell.write("echo OUT-$((40+2)) \"${SECRET_KEY:-clean}\"; pwd\n")
            self.read_until(shell, "OUT-42 clean")
            self.read_until(shell, folder)
            shell.resize(77, 21)
            shell.write("stty size\n")
            self.read_until(shell, "21 77")
            shell.write("sleep 60 &\necho BG-$!\n")
            end = time.monotonic() + 10
            while not (found := re.search(r"BG-(\d+)", self.buffer)):  # в эхе команды цифр нет: там «$!»
                self.assertLess(time.monotonic(), end, self.buffer[-500:])
                self.buffer += shell.read()
                time.sleep(.05)
            background = int(found[1])
            shell.write("printf 'Юникод-ок\\n'\n")
            self.read_until(shell, "Юникод-ок")
            shell.close()
            self.assertFalse(shell.alive())
            self.assertTrue(wait_gone(background), "фоновая задача пережила закрытие терминала")

    def test_exit_is_detected(self):
        from app.terminal import PosixShell

        with patch.dict(os.environ, {"SHELL": "/bin/sh"}):
            shell = PosixShell(Path.home(), 80, 24)
        shell.write("exit\n")
        end = time.monotonic() + 5
        while shell.alive() and time.monotonic() < end:
            shell.read()
            time.sleep(.05)
        self.assertFalse(shell.alive())
        while shell.read():  # остаток вывода после выхода ещё отдаётся, затем — пусто, без исключений
            pass
        self.assertEqual(shell.read(), "")
        shell.close()


if __name__ == "__main__":
    unittest.main()
