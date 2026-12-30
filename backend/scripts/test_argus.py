"""Интеграция Argus: мост MCP, состояния виджета, MCP для агентов, проверка загрузки.

Мост подменяется скриптом на Python, который отвечает как `argus.exe --mcp`.
Проверка с настоящим мостом: ARGUS_EXE=путь\\к\\argus.exe (Argus при этом не запускается).
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.exceptions import AppError
from app.api.exception_handlers import STATUS_CODES
from app.services import addons, argus
from app.integrations import argus_processes
from app.api.router.v1.argus import router
from app.api.exception_handlers import register_exception_handlers

OVERVIEW = {"cpu": {"name": "Test CPU", "usagePercent": 12.5}, "memory": {"usedMiB": 4096, "totalMiB": 16384, "usedPercent": 25.0},
            "gpus": [], "disks": [], "networkAdapters": [], "processes": {"count": 100}}
TOP = {"sortedBy": "cpu", "programs": [{"name": "python.exe", "processes": 2, "cpuPercent": 7.5, "memoryMiB": 120.0}]}

# Поддельный мост: на каждый tools/call берёт следующий ответ из файла сценария.
FAKE = textwrap.dedent("""
    import json, sys
    script = json.load(open(sys.argv[1], encoding="utf-8"))
    if script.get("die"):
        sys.stderr.write(script["die"] + "\\n"); sys.stderr.flush(); sys.exit(1)
    answers = script["answers"]
    calls = 0
    for line in sys.stdin:
        msg = json.loads(line)
        if "id" not in msg:
            continue
        if msg["method"] == "initialize":
            result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "argus", "version": "0.9.1"}}
        else:
            answer = answers[min(calls, len(answers) - 1)]
            calls += 1
            if answer.get("by_tool"):
                answer = answer["by_tool"][msg["params"]["name"]]
            result = {"content": [{"type": "text", "text": answer["text"]}], "isError": answer.get("error", False)}
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}) + "\\n")
        sys.stdout.flush()
""")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.providers = list(addons.local_providers)
        argus.configure(self.dir)
        addons.configure(self.dir)
        argus._cache.clear()
        (self.dir / "fake.py").write_text(FAKE, "utf-8")
        self.exe = self.dir / "argus.exe"
        self.exe.write_bytes(b"MZ")

    def tearDown(self):
        argus.close_bridge()
        addons.local_providers[:] = self.providers
        self.tmp.cleanup()

    def script(self, **data):
        path = self.dir / "script.json"
        path.write_text(json.dumps(data), "utf-8")
        return patch.object(argus.Bridge, "command", staticmethod(lambda exe: [sys.executable, "-I", str(self.dir / "fake.py"), str(path)]))


@unittest.skipUnless(os.name == "nt", "Argus работает только на Windows")
class BridgeTests(Base):
    def snapshot(self):
        argus._cache.clear()
        with patch.object(argus, "find_app", return_value={"path": self.exe, "kind": "portable"}):
            return argus.snapshot("cpu")

    def test_snapshot_reads_overview_and_top_programs(self):
        argus._save_settings({"enabled": True})
        answers = [{"by_tool": {"get_overview": {"text": json.dumps(OVERVIEW)}, "list_processes": {"text": json.dumps(TOP)}}}]
        with self.script(answers=answers):
            result = self.snapshot()
        self.assertEqual(result["state"], "ok")
        self.assertEqual(result["overview"]["cpu"]["usagePercent"], 12.5)
        self.assertEqual(result["top"]["programs"][0]["name"], "python.exe")

    def test_refusals_become_states(self):
        argus._save_settings({"enabled": True})
        cases = {
            "Argus is not running. Start Argus, then try again.": "stopped",
            "AI access is turned off in Argus.": "access_off",
            "Argus has not taken its first sample yet.": "starting",
            "Argus answered in a form this program cannot read.": "outdated",
            "Something else.": "error",
        }
        for text, state in cases.items():
            with self.subTest(text=text), self.script(answers=[{"text": text, "error": True}]):
                argus.close_bridge()
                result = self.snapshot()
                self.assertEqual(result["state"], state)
                self.assertEqual(result["message"], text)

    def test_busy_is_retried_once(self):
        argus._save_settings({"enabled": True})
        answers = [{"text": "Argus is busy answering another request.", "error": True}, {"text": json.dumps(OVERVIEW)}]
        with self.script(answers=answers):
            self.assertEqual(argus.ask(self.exe, "get_overview", {}), OVERVIEW)

    def test_bridge_that_exits_reports_stderr(self):
        message = "argus --mcp: Argus is being updated; connect again once the update is done"
        with self.script(die=message), self.assertRaises(argus.Unavailable) as error:
            argus.ask(self.exe, "get_overview", {})
        self.assertEqual(error.exception.state, "updating")
        self.assertIn("being updated", error.exception.message)

    def test_snapshot_without_widget_or_app(self):
        self.assertEqual(argus.snapshot("cpu")["state"], "disabled")
        argus._save_settings({"enabled": True})
        with patch.object(argus, "find_app", return_value=None):
            self.assertEqual(argus.snapshot("cpu")["state"], "missing")


class McpTests(Base):
    def test_agents_get_stdio_server_only_when_enabled(self):
        app = {"path": self.exe, "kind": "portable"}
        with patch.object(argus, "find_app", return_value=app), patch.object(argus, "unsupported", return_value=None):
            self.assertEqual(addons.claude_mcp(), {})
            argus._save_settings({"enabled": True, "mcp": True})
            self.assertEqual(addons.claude_mcp(), {"argus": {"type": "stdio", "command": str(self.exe), "args": ["--mcp"]}})
            args, env = addons.codex_mcp()
            self.assertEqual(args, ["-c", f"mcp_servers.argus.command={json.dumps(str(self.exe))}", "-c", 'mcp_servers.argus.args=["--mcp"]'])
            self.assertEqual(env, {})
            argus._save_settings({"enabled": True, "mcp": False})
            self.assertEqual(addons.claude_mcp(), {})

    def test_builtin_name_wins_over_addon(self):
        addon = [{"name": "argus", "url": "https://example.com/mcp", "headers": {}}, {"name": "linear", "url": "https://mcp.linear.app/mcp", "headers": {}}]
        argus._save_settings({"enabled": True})
        with patch.object(argus, "find_app", return_value={"path": self.exe, "kind": "portable"}), \
                patch.object(argus, "unsupported", return_value=None), patch.object(addons, "mcp_servers", return_value=addon):
            servers = addons.claude_mcp()
            self.assertEqual(servers["argus"]["type"], "stdio")
            self.assertEqual(servers["linear"]["type"], "http")
            args, _ = addons.codex_mcp()
            self.assertNotIn("https://example.com/mcp", " ".join(args))
            self.assertIn('mcp_servers.linear.url="https://mcp.linear.app/mcp"', args)

    def test_toggle_bumps_generation(self):
        before = addons.generation
        with patch.object(argus, "unsupported", return_value=None), patch.object(argus, "find_app", return_value=None), \
                patch.object(argus, "_processes", return_value=[]):
            argus.put_settings(argus.SettingsIn(enabled=True))
        self.assertGreater(addons.generation, before)
        self.assertTrue(argus.settings()["enabled"])


class ProcessApiTests(Base):
    def setUp(self):
        super().setUp()
        app = FastAPI()
        register_exception_handlers(app)
        app.include_router(router, prefix="/api")
        self.client = TestClient(app)
        self.body = {"pid": 8532, "name": "sample.exe", "started": "134423466081894538", "confirmed": True}

    def test_require_enabled_widget_and_live_access(self):
        with patch.object(argus, "Processes") as processes, patch.object(argus, "unsupported", return_value=None):
            self.assertEqual(self.client.get("/api/argus/processes").status_code, 403)
            self.assertEqual(self.client.post("/api/argus/processes/stop", json=self.body).status_code, 403)
            argus._save_settings({"enabled": True})
            with patch.object(argus, "find_app", return_value={"path": self.exe}), \
                    patch.object(argus, "ask", side_effect=argus.Unavailable("access_off", "")):
                self.assertEqual(self.client.post("/api/argus/processes/stop", json=self.body).status_code, 409)
            processes.assert_not_called()

    def test_stop_only_confirmed_one(self):
        url = "/api/argus/processes/stop"
        with patch.object(argus, "_process_access") as access:
            for change in ({"confirmed": False}, {"pid": 4}, {"pid": -1}, {"started": 123}, {"tree": True}):
                self.assertIn(self.client.post(url, json={**self.body, **change}).status_code, (400, 422))
            access.assert_not_called()
            self.assertEqual(self.client.post(url, json=self.body).json(), {"stopped": 8532})
            access.return_value.stop.assert_called_once_with(8532, "sample.exe", self.body["started"])


@unittest.skipUnless(os.name == "nt", "Проверка процессов Windows")
class WindowsProcessTests(unittest.TestCase):
    def test_protection(self):
        processes = argus_processes.Processes()
        rows = processes.rows()
        self.assertTrue(next(r for r in rows if r["pid"] == os.getpid())["blocked"])
        for name, elevated in [(r"C:\Tools\argus.exe", False), (r"C:\Windows\explorer.exe", False),
                               (r"C:\Tools\codex.exe", False), (r"C:\Tools\demo.exe", True)]:
            self.assertTrue(argus_processes._reason(100, Path(name), elevated, set(), Path(r"C:\Windows")))

    def test_stop_selected_process_only(self):
        # Одинаковые программы. Для теста разрешаем только первый дочерний процесс.
        cmd = [sys._base_executable, "-I", "-c", "import time; time.sleep(20)"]
        with subprocess.Popen(cmd) as child, subprocess.Popen(cmd) as other:
            try:
                processes = argus_processes.Processes()
                row = next(r for r in processes.rows() if r["pid"] == child.pid)
                self.assertTrue(row["blocked"])
                with self.assertRaises(AppError) as error:
                    processes.stop(child.pid, row["name"], row["started"])
                self.assertEqual(STATUS_CODES[type(error.exception)], 403)
                processes.protected.remove(child.pid)
                for name, started in [(row["name"], "0"), ("another.exe", row["started"])]:
                    with self.assertRaises(AppError) as error:
                        processes.stop(child.pid, name, started)
                    self.assertEqual(STATUS_CODES[type(error.exception)], 409)
                    self.assertIsNone(child.poll())
                if next(r for r in processes.rows() if r["pid"] == child.pid)["blocked"]:
                    self.skipTest("Тестовый Python запущен с повышенными правами или из папки Windows")
                processes.stop(child.pid, row["name"], row["started"])
                self.assertEqual(child.poll(), 1)
                self.assertIsNone(other.poll())
            finally:
                child.kill()
                other.kill()


class Response(BytesIO):
    pass


class DownloadTests(Base):
    def test_hash_from_digest_or_sums(self):
        good = "a" * 64
        self.assertEqual(argus._expected_hash({"name": "Argus_1_x64.exe", "digest": f"sha256:{good}"}, None), good)
        sums = f"{'b' * 64}  Argus_1_x64-setup.exe\n{good} *Argus_1_x64.exe\n".encode()
        with patch.object(argus, "urlopen", return_value=Response(sums)):
            self.assertEqual(argus._expected_hash({"name": "Argus_1_x64.exe"}, {"browser_download_url": "https://x/SHA256SUMS.txt"}), good)
        with self.assertRaises(RuntimeError):
            argus._expected_hash({"name": "Argus_1_x64.exe"}, None)

    def test_download_checks_size_and_hash(self):
        body = b"argus" * 1000
        asset = {"name": "a.exe", "size": len(body), "browser_download_url": "https://x/a.exe"}
        target = self.dir / "out.exe"
        with patch.object(argus, "urlopen", side_effect=lambda *a, **k: Response(body)):
            argus._download(asset, target, hashlib.sha256(body).hexdigest())
            self.assertEqual(target.read_bytes(), body)
            target.unlink()
            with self.assertRaises(RuntimeError):
                argus._download(asset, target, "0" * 64)
            self.assertFalse(target.exists())
            self.assertFalse(target.with_name("out.exe.part").exists())
            with self.assertRaises(RuntimeError):
                argus._download({**asset, "size": len(body) - 1}, target, hashlib.sha256(body).hexdigest())


@unittest.skipUnless(os.environ.get("ARGUS_EXE"), "ARGUS_EXE не задан")
class RealBridgeTests(unittest.TestCase):
    def test_real_bridge_answers(self):
        try:
            result = argus.ask(Path(os.environ["ARGUS_EXE"]), "get_overview", {})
            self.assertIn("cpu", result)
        except argus.Unavailable as error:
            self.assertIn(error.state, {"stopped", "access_off", "starting"}, error.message)
        finally:
            argus.close_bridge()


if __name__ == "__main__":
    unittest.main()
