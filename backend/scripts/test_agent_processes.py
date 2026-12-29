"""Агенты, пережившие прошлый сервер: новый сервер завершает их до возобновления чатов. Без вызова моделей."""
import asyncio
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import psutil

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / "scripts"))
from app.agent_processes import AgentProcesses

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
SLEEP = "import time; time.sleep(120)"
# Агент с фоновой командой: закрытый stdin его не останавливает.
AGENT = (f"import subprocess, sys, time; p = subprocess.Popen([sys.executable, '-c', {SLEEP!r}]); "
         "print(p.pid, flush=True); time.sleep(120)")
# Сервер: запускает агента, записывает его в журнал и заканчивается, как при обновлении, — os._exit.
SERVER = """
import os, subprocess, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from app.agent_processes import AgentProcesses
agent = subprocess.Popen([sys.executable, "-c", sys.argv[3]], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
command = int(agent.stdout.readline())
AgentProcesses(Path(sys.argv[2])).add(agent.pid, "chat")
print(agent.pid, command, flush=True)
if sys.argv[4] == "wait":
    sys.stdin.readline()
os._exit(0)
"""


def alive(pid):
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


def git_bash():
    git = shutil.which("git") if os.name == "nt" else None
    # git.exe бывает в Git/cmd, Git/bin и Git/mingw64/bin
    return next((p for d in (Path(git).resolve().parents if git else ()) if (p := d / "bin" / "bash.exe").is_file()
                 and (d / "usr" / "bin" / "ps.exe").is_file()), None)


class AgentProcessesTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "agent-processes.json"
        self.pids = []
        self.addCleanup(self.kill_all)

    def kill_all(self):
        for pid in self.pids:
            try:
                psutil.Process(pid).kill()
            except psutil.Error:
                pass

    def spawn(self, code=SLEEP):
        process = subprocess.Popen([sys.executable, "-c", code], creationflags=NO_WINDOW,
                                   stdout=subprocess.PIPE, stdin=subprocess.PIPE)
        self.pids.append(process.pid)
        self.addCleanup(lambda: (process.kill(), process.wait(), process.stdout.close(), process.stdin.close()))
        return process

    def server(self, mode, code=AGENT):
        process = subprocess.Popen([sys.executable, "-c", SERVER, str(BACKEND), str(self.path), code, mode],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, creationflags=NO_WINDOW)
        self.addCleanup(lambda: (process.kill(), process.wait(), process.stdout.close(), process.stdin.close()))
        agent, command = map(int, process.stdout.readline().split())
        self.pids += [agent, command]
        return process, agent, command

    def records(self):
        return json.loads(self.path.read_text("utf-8")) if self.path.exists() else []

    def test_agent_of_dead_server_is_killed_with_its_commands(self):
        server, agent, command = self.server("exit")
        server.wait(10)
        self.assertTrue(alive(agent) and alive(command), "агент должен пережить сервер — иначе проверять нечего")
        with self.assertLogs("app.agent_processes", "WARNING"):
            self.assertEqual(AgentProcesses(self.path).reap(), ["chat"])
        self.assertFalse(alive(agent))
        self.assertFalse(alive(command))
        self.assertEqual(self.records(), [])
        self.assertEqual(AgentProcesses(self.path).reap(), [])

    @unittest.skipUnless(git_bash(), "нужен Git Bash")
    def test_nested_git_bash_command_is_killed_but_detached_one_survives(self):
        nested, detached = (f"120.{random.randrange(10 ** 8, 10 ** 9)}" for _ in range(2))
        script = Path(self.temp.name) / "build.sh"
        script.write_text(f"sleep {nested}\necho done\n", "utf-8", newline="\n")
        bash = [str(git_bash()), "-c"]
        code = (f"import subprocess, time; subprocess.run({bash + [f'(nohup sleep {detached} >/dev/null 2>&1 &); exit 0']!r}, "
                "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL); "
                f"p = subprocess.Popen({bash + [f'bash {script.as_posix()}; true']!r}, stdin=subprocess.DEVNULL, "
                "stdout=subprocess.DEVNULL); print(p.pid, flush=True); time.sleep(120)")

        def find(mark):
            for process in psutil.process_iter(["name", "cmdline"]):
                if process.info["name"] == "sleep.exe" and (process.info["cmdline"] or [])[-1:] == [mark]:
                    return process.pid
            return None

        def wait(mark):
            deadline = time.monotonic() + 10
            while (pid := find(mark)) is None and time.monotonic() < deadline:
                time.sleep(.1)
            self.assertIsNotNone(pid, "команда не запустилась")
            self.pids.append(pid)
            return pid

        server, agent, _ = self.server("exit", code)
        server.wait(10)
        inner, outer = wait(nested), wait(detached)
        self.assertNotIn(inner, [p.pid for p in psutil.Process(agent).children(recursive=True)],
                         "Windows видит команду в дереве — обходной путь больше не нужен")
        with self.assertLogs("app.agent_processes", "WARNING"):
            self.assertEqual(AgentProcesses(self.path).reap(), ["chat"])
        self.assertFalse(alive(agent))
        self.assertFalse(alive(inner))
        self.assertTrue(alive(outer))

    def test_agent_of_running_server_is_left_alone(self):
        _, agent, command = self.server("wait")
        self.assertEqual(AgentProcesses(self.path).reap(), [])
        self.assertTrue(alive(agent) and alive(command))
        self.assertEqual([r["pid"] for r in self.records()], [agent])

    def test_reused_pid_is_not_killed(self):
        other = self.spawn()
        gone = {"pid": 2 ** 22 + 12345, "started": 1.0, "name": "omnex"}
        real = {"pid": other.pid, "started": psutil.Process(other.pid).create_time(), "name": psutil.Process(other.pid).name()}
        for wrong in ({"started": real["started"] - 60}, {"name": "claude.exe"}):
            self.path.write_text(json.dumps([{**real, **wrong, "sid": "s", "server": gone}]), "utf-8")
            self.assertEqual(AgentProcesses(self.path).reap(), [])
            self.assertEqual(self.records(), [])
        self.assertTrue(alive(other.pid))

    def test_server_restarted_in_same_process(self):
        # Linux и macOS: после обновления сервер перезапускает себя через exec, номер процесса прежний.
        AgentProcesses(self.path).add(self.spawn().pid, "chat")
        with self.assertLogs("app.agent_processes", "WARNING"):
            self.assertEqual(AgentProcesses(self.path).reap(), ["chat"])

    def test_own_agents_survive_reap_and_release_forgets_closed(self):
        journal = AgentProcesses(self.path)
        first, second = self.spawn(), self.spawn()
        journal.add(first.pid, "one")
        journal.add(second.pid, "two")
        journal.add(None, "без процесса")
        self.assertEqual(journal.reap(), [])
        journal.release(first.pid)  # ещё работает: запись нужна следующему серверу
        self.assertEqual([r["sid"] for r in self.records()], ["one", "two"])
        first.kill()
        first.wait()
        journal.release(first.pid)
        journal.release(None)
        self.assertEqual([r["sid"] for r in self.records()], ["two"])
        self.assertTrue(alive(second.pid))

    def test_server_started_by_agent_does_not_kill_itself(self):
        me = psutil.Process()
        parent = me.parent()
        gone = {"pid": 2 ** 22 + 12345, "started": 1.0, "name": "omnex"}
        self.path.write_text(json.dumps([{"pid": parent.pid, "started": parent.create_time(), "name": parent.name(),
                                          "sid": "s", "server": gone}]), "utf-8")
        with self.assertLogs("app.agent_processes", "WARNING"), \
                patch("app.agent_processes.psutil.wait_procs"), patch.object(psutil.Process, "kill", autospec=True) as kill:
            AgentProcesses(self.path).reap()
        self.assertFalse({p.args[0].pid for p in kill.call_args_list} & {me.pid, parent.pid})

    def test_broken_journal(self):
        for text in ("", "{", "{}", '[1, null, {"pid": "x"}, {"sid": "s"}]'):
            self.path.write_text(text, "utf-8")
            self.assertEqual(AgentProcesses(self.path).reap(), [])


class WorkerTest(unittest.IsolatedAsyncioTestCase):
    async def test_claude_cli_is_recorded_while_connected(self):
        import test_background_turns as background

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            child = subprocess.Popen([sys.executable, "-c", SLEEP], creationflags=NO_WINDOW)

            class CLI(background.FakeCLI):
                def __init__(self, options=None):
                    super().__init__(options)
                    self._transport = SimpleNamespace(_process=SimpleNamespace(pid=child.pid, returncode=None))

                async def __aexit__(self, *exc):
                    child.kill()
                    child.wait()
                    await super().__aexit__(*exc)

            try:
                with patch("app.runner.sdk.ClaudeSDKClient", CLI), \
                        patch("app.runner.sessinfo.get_session_info", return_value=None), \
                        patch("app.runtime.claude.cli_binary", return_value="claude"):
                    mgr = background.Manager(self.config(root))
                    chat = mgr.conversations.create("recorded", str(root), "claude")
                    await mgr.send("recorded", "привет", None)
                    path = root / "agent-processes.json"
                    await self.until(lambda: path.exists() and not chat.busy)
                    [record] = json.loads(path.read_text("utf-8"))
                    self.assertEqual((record["pid"], record["sid"]), (child.pid, chat.data["agents"]["claude"]["sid"]))
                    self.assertEqual(record["server"]["pid"], os.getpid())
                    await mgr.shutdown()
                    self.assertEqual(json.loads(path.read_text("utf-8")), [])
            finally:
                child.kill()
                child.wait()

    @staticmethod
    def config(root):
        from app.config import Config
        return Config(host="127.0.0.1", port=1, auth_user="u", auth_password_hash="x", totp_secret=None, secret_key=b"x" * 32,
                      session_days=1, cookie_secure=False, allowed_origins=frozenset(), project_roots=("*",),
                      permission_mode="default", model=None, cli_path=None, idle_timeout=60, data_dir=root,
                      tg_bot_token=None, tg_allowed_ids=frozenset())

    async def until(self, condition, timeout=5):
        deadline = time.monotonic() + timeout
        while not condition():
            self.assertLess(time.monotonic(), deadline, "не дождались")
            await asyncio.sleep(.02)

    async def test_codex_app_server_is_recorded_until_exit(self):
        from app.codex_app import AppServer

        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "agent-processes.json"
            server = AppServer([sys.executable, "-c", SLEEP], temp, dict(os.environ), asyncio.get_running_loop(),
                               lambda msg: None, lambda s: None, processes=AgentProcesses(path), sid="codex")
            self.assertEqual([(r["pid"], r["sid"]) for r in json.loads(path.read_text("utf-8"))], [(server.proc.pid, "codex")])
            await asyncio.to_thread(server.kill)
            await self.until(lambda: json.loads(path.read_text("utf-8")) == [])


if __name__ == "__main__":
    unittest.main()
