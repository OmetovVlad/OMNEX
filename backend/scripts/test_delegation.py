import asyncio
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock

from app.accounts import Account
from app.agents import Registry
from app.config import norm_path
from app.delegation import Call, Delegation, Team
from app.delegation_files_mcp import Workspace
from app.delegation_mcp import handle
from app.delegation_worktree import Worktree


class DelegationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.accounts = {engine: Account(f"{engine}-id", engine, engine.title(), "system")
                         for engine in ("claude", "codex")}
        accounts = SimpleNamespace(prepare=Mock(), require=Mock(side_effect=self.require),
                                   require_ready=Mock(side_effect=self.require))
        self.mgr = SimpleNamespace(cfg=SimpleNamespace(data_dir=self.root, path_allowed=lambda p: p == norm_path(str(self.root))),
                                   accounts=accounts, workers={}, _publish=Mock(), publish_all=Mock(),
                                   codex_limits=SimpleNamespace(invalidate=Mock()),
                                   prefs=SimpleNamespace(get=lambda _: {"mode": "plan"}))
        self.mgr.agents = Registry(self.mgr, self.root / "agents")
        self.dispatch = self.mgr.delegation = Delegation(self.mgr)
        self.addAsyncCleanup(self.dispatch.close)
        self.mgr.workers["parent"] = SimpleNamespace(cwd=str(self.root), busy=True, closing=False)
        self.dispatch.save(str(self.root), Team(workers=[
            {"name": engine, "account": account.id, "model": f"{engine}-model"}
            for engine, account in self.accounts.items()
        ]))

    def require(self, account_id, engine=None):
        for account in self.accounts.values():
            if account.id == account_id and engine in (None, account.engine):
                return account
        raise ValueError("Аккаунт не найден")

    def call(self, worker, task="Проверь README"):
        return self.dispatch.call(Call(sid="parent", action="delegate", worker=worker, title="Проверка", task=task))

    async def test_dispatches_each_engine_and_persists_result(self):
        async def execute(run):
            self.dispatch._item(run, {"id": "answer", "kind": "text", "text": "Готово"})
            return f"Результат {run.account.id}"

        self.dispatch._claude = AsyncMock(side_effect=execute)
        self.dispatch._codex = AsyncMock(side_effect=execute)
        for engine in self.accounts:
            result = await self.call(engine)
            self.assertEqual((result["status"], result["engine"], result["summary"]),
                             ("completed", engine, f"Результат {engine}-id"))
            self.assertEqual(await self.call(engine), result)
            with self.assertRaisesRegex(ValueError, "уже назначен"):
                await self.call(engine, "Другое поручение")
            self.dispatch.end_turn("parent")
            reloaded = Registry(self.mgr, self.root / "agents")
            self.assertEqual(reloaded.get("parent", result["id"])["account_name"], engine.title())
            self.assertEqual(reloaded.items_of("parent", result["id"])[0]["text"], "Готово")
        self.dispatch._claude.assert_awaited_once()
        self.dispatch._codex.assert_awaited_once()

    async def test_stop_uses_registry_and_preserves_turn_limit(self):
        started = asyncio.Event()

        async def execute(_run):
            started.set()
            await asyncio.Future()

        self.dispatch._codex = execute
        task = asyncio.create_task(self.call("codex"))
        await asyncio.wait_for(started.wait(), 2)
        node = self.mgr.agents.active("parent")[0]
        self.assertTrue(self.dispatch.account_in_use("codex-id"))
        await self.mgr.agents.stop("parent", node["id"])
        self.assertEqual((await task)["status"], "stopped")
        self.assertFalse(self.dispatch.account_in_use("codex-id"))
        with self.assertRaisesRegex(ValueError, "уже назначен"):
            await self.call("claude")

    async def test_cancellation_of_parent_terminates_running_worker(self):
        started = asyncio.Event()

        async def execute(_run):
            started.set()
            await asyncio.Future()

        self.dispatch._claude = execute
        task = asyncio.create_task(self.call("claude"))
        await asyncio.wait_for(started.wait(), 2)
        self.dispatch.interrupt("parent")
        with self.assertRaisesRegex(ValueError, "активного хода"):
            await self.call("codex")
        self.dispatch.end_turn("parent")
        self.assertEqual((await task)["status"], "stopped")

    async def test_profiles_are_project_scoped_and_tokens_session_scoped(self):
        with self.assertRaisesRegex(ValueError, "списка"):
            await self.call("unlisted")
        self.assertNotEqual(self.dispatch.token("parent"), self.dispatch.token("elsewhere"))
        self.assertEqual(Delegation(self.mgr).team(str(self.root)), self.dispatch.team(str(self.root)))
        self.mgr.workers["parent"].cwd = str(self.root.parent)
        with self.assertRaisesRegex(ValueError, "папку проекта"):
            await self.call("claude")
        self.assertEqual([tool["name"] for tool in handle({"method": "tools/list"})["tools"]],
                         ["list_workers", "delegate"])

    async def test_edit_requires_project_and_parent_permissions(self):
        body = Call(sid="parent", action="delegate", worker="codex", task="Правка", edit=True)
        with self.assertRaisesRegex(ValueError, "разрешением на редактирование"):
            await self.dispatch.call(body)
        self.dispatch.save(str(self.root), Team(workers=[{
            "name": "codex", "account": "codex-id", "model": "codex-model", "access": "worktree",
        }]))
        with self.assertRaisesRegex(ValueError, "разрешением на редактирование"):
            await self.dispatch.call(body)


class WorktreeTests(unittest.TestCase):
    def test_patch_contains_only_executor_changes(self):
        with TemporaryDirectory() as dirname:
            root = Path(dirname).resolve()
            source = root / "source"
            source.mkdir()

            def git(*args):
                return subprocess.run(["git", *args], cwd=source, capture_output=True, check=True).stdout

            git("init", "-q")
            file = source / "notes.txt"
            file.write_bytes(b"committed\n")
            (source / "remove.txt").write_bytes(b"delete me\n")
            (source / ".gitignore").write_bytes(b".env\n")
            git("add", ".")
            git("-c", "user.name=Smoke", "-c", "user.email=smoke@example.test", "commit", "-qm", "base")
            file.write_bytes(b"local change\n")
            (source / "local.txt").write_bytes(b"new local file\n")
            (source / ".env").write_bytes(b"ignored\n")
            worktree = Worktree(str(source), root / "task", lambda p: Path(p) == source)
            try:
                task = Path(worktree.create())
                self.assertEqual((task / "notes.txt").read_text(encoding="utf-8"), "local change\n")
                self.assertEqual((task / "local.txt").read_bytes(), b"new local file\n")
                self.assertFalse((task / ".env").exists())
                (task / "notes.txt").write_bytes(b"executor change\n")
                (task / "remove.txt").unlink()
                (task / "new.txt").write_bytes(b"executor file\n")
                patch = worktree.diff()
                self.assertIn(b"-local change", patch)
                self.assertIn(b"+executor change", patch)
                self.assertIn(b"+executor file", patch)
                self.assertIn(b"-delete me", patch)
                self.assertNotIn(b"local.txt", patch)
                self.assertEqual(file.read_bytes(), b"local change\n")
                self.assertFalse((source / "new.txt").exists())
            finally:
                worktree.close()
            self.assertFalse(task.exists())


class WorkspaceToolTests(unittest.TestCase):
    def test_scoped_files_and_edit_modes(self):
        with TemporaryDirectory() as dirname:
            parent = Path(dirname)
            root = parent / "root"
            root.mkdir()
            (root / ".git").write_bytes(b"outside metadata")
            (parent / "outside.txt").write_bytes(b"outside")
            (root / "notes.txt").write_bytes(b"first\r\nsecond\r\n")
            reader = Workspace(root)
            self.assertEqual(reader.call("read_file", {"path": "notes.txt", "line": 2})["content"], "second\r\n")
            self.assertEqual([x["name"] for x in reader.call("list_files", {"path": "."})["entries"]], ["notes.txt"])
            self.assertEqual(len(reader.handle({"method": "tools/list"})["tools"]), 2)
            for path in ("../outside.txt", str(parent / "outside.txt"), ".git"):
                with self.assertRaisesRegex(ValueError, "вне доступной"):
                    reader.call("read_file", {"path": path})
            with self.assertRaisesRegex(ValueError, "недоступен"):
                reader.call("write_file", {"path": "notes.txt", "content": "changed"})
            writer = Workspace(root, writable=True)
            writer.call("replace_text", {"path": "notes.txt", "old": "second\n", "new": "updated\n"})
            self.assertEqual((root / "notes.txt").read_bytes(), b"first\r\nupdated\r\n")
            writer.call("write_file", {"path": "dir/file.txt", "content": "new"})
            self.assertEqual((root / "dir" / "file.txt").read_bytes(), b"new")
