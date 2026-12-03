"""Ход Codex заканчивается вместе с процессом codex exec, а не с EOF его пайпов.

Регрессия: Codex запустил dev-сервер через Start-Process с перенаправлением вывода, сервер
унаследовал наши пайпы stdout/stderr и держал их открытыми. EOF не приходил, ход висел
вечно, а следующие сообщения копились в очереди чата.
"""
import asyncio
import ctypes
import os
import signal
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app import codex
from app.accounts import system_account
from app.codex import CodexWorker, Store

# Имитация `codex exec --json`: запускает «dev-сервер», который наследует все наследуемые
# дескрипторы (как Start-Process с -RedirectStandardOutput), отвечает и выходит.
FAKE_CODEX = textwrap.dedent('''
    import json, os, subprocess, sys, tempfile
    sys.stdin.read()
    if os.name == "nt":
        inherit = {"close_fds": False}
    else:
        inherit = {"pass_fds": (os.dup(1), os.dup(2))}
    # Не лаунчер venv, а сам интерпретатор: иначе PID указывает на обёртку, а не на «сервер».
    python = getattr(sys, "_base_executable", sys.executable)
    # cwd вне папки теста: убитый процесс отпускает рабочую папку с задержкой.
    server = subprocess.Popen([python, "-c", "import time; time.sleep(30)"], cwd=tempfile.gettempdir(),
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **inherit)
    with open(sys.argv[1], "w") as f:
        f.write(str(server.pid))
    for event in (
        {"type": "item.completed", "item": {"id": "item_0", "type": "agent_message", "text": "Локалка запущена"}},
        {"type": "turn.completed", "usage": {"input_tokens": 1, "output_tokens": 1}},
    ):
        print(json.dumps(event, ensure_ascii=False), flush=True)
''')

NO_CONTEXT = {"context": None, "context_window": None, "context_usage": None, "context_model": None}


def alive(pid: int) -> bool:
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True
    k32 = ctypes.WinDLL("kernel32")
    k32.OpenProcess.restype = ctypes.c_void_p
    handle = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        return bool(k32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))) and code.value == 259
    finally:
        k32.CloseHandle(ctypes.c_void_p(handle))


class TurnEndTests(unittest.IsolatedAsyncioTestCase):
    def make_worker(self, directory: str) -> CodexWorker:
        store = Store(Path(directory))
        data = store.create("test", directory)
        mgr = SimpleNamespace(
            cfg=SimpleNamespace(data_dir=Path(directory), idle_timeout=.02), codex=store,
            account_for=lambda *args: system_account("codex"), accounts=SimpleNamespace(prepare=lambda _: None),
            prefs=SimpleNamespace(get=lambda _: {"model": None, "effort": None, "mode": "bypassPermissions"}),
            codex_limits=SimpleNamespace(invalidate=lambda _: None),
            publish=lambda *a: None, publish_all=lambda *a: None, worker_done=lambda w: None)
        return CodexWorker(mgr, "test", data)

    async def test_background_process_holding_pipes_does_not_block_turn(self):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / "fake_codex.py"
            script.write_text(FAKE_CODEX, "utf-8")
            pid_file = Path(directory) / "server.pid"
            args = [sys.executable, str(script), str(pid_file)]
            try:
                with patch.object(CodexWorker, "_args", lambda self, paths: args), \
                        patch.object(codex, "_PIPE_DRAIN_SECONDS", .3), \
                        patch("app.codex.read_context", return_value=NO_CONTEXT):
                    worker = self.make_worker(directory)
                    started = time.monotonic()
                    worker.send("запусти локалку", [])
                    await asyncio.wait_for(worker.task, 10)
                elapsed = time.monotonic() - started
                kinds = [i["kind"] for i in worker.items]
                self.assertLess(elapsed, 5)
                self.assertFalse(worker.busy)
                self.assertIn("Локалка запущена", [i.get("text") for i in worker.items])
                self.assertIn("result", kinds)
                self.assertNotIn("error", kinds)
                # Фоновый процесс, который пользователь просил запустить, не трогаем.
                self.assertTrue(alive(int(pid_file.read_text())))
            finally:
                if pid_file.exists():
                    pid = int(pid_file.read_text())
                    try:
                        os.kill(pid, signal.SIGTERM)
                    except OSError:
                        pass
                    deadline = time.monotonic() + 5  # иначе сервер ещё держит временную папку
                    while alive(pid) and time.monotonic() < deadline:
                        time.sleep(.05)

    async def test_spawn_failure_ends_turn_with_error(self):
        with tempfile.TemporaryDirectory() as directory:
            missing = str(Path(directory) / "no-such-codex.exe")
            with patch.object(CodexWorker, "_args", lambda self, paths: [missing]), \
                    patch("app.codex.read_context", return_value=NO_CONTEXT):
                worker = self.make_worker(directory)
                worker.send("привет", [])
                await asyncio.wait_for(worker.task, 10)
            self.assertFalse(worker.busy)
            self.assertEqual(worker.items[-1]["kind"], "error")
            self.assertEqual(sum(i["kind"] == "error" for i in worker.items), 1)


if __name__ == "__main__":
    unittest.main()
