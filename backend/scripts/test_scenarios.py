"""Scenarios: model, git flow on a temporary repository, engine with fake agents, Linear polling.

No live model requests and no network: Linear calls are patched, Git publishes into a local bare remote.

    TMP=D:/Projects/tmp TEMP=D:/Projects/tmp .venv/Scripts/python.exe -m unittest scripts/test_scenarios.py
"""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.scenarios import engine as engine_mod, gitflow, model, steps, templates  # noqa: E402
from app.scenarios.engine import Scenarios  # noqa: E402


def sh(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def make_repo(root: Path) -> tuple[Path, Path]:
    """Main repository with a bare origin: branches prod and test, node_modules in the main copy."""
    remote, repo = root / "remote.git", root / "project"
    subprocess.run(["git", "init", "--bare", "-q", "-b", "prod", str(remote)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "prod", str(repo)], check=True)
    sh(repo, "config", "user.name", "Test")
    sh(repo, "config", "user.email", "test@example.com")
    sh(repo, "config", "commit.gpgsign", "false")
    (repo / ".gitignore").write_text("/node_modules\n.env.local\n", "utf-8")
    (repo / "app.txt").write_text("base\n", "utf-8")
    (repo / "package-lock.json").write_text('{"lock": 1}\n', "utf-8")
    sh(repo, "add", "-A")
    sh(repo, "commit", "-qm", "init")
    sh(repo, "remote", "add", "origin", str(remote))
    sh(repo, "push", "-q", "origin", "prod")
    sh(repo, "push", "-q", "origin", "prod:test")
    (repo / "node_modules" / "pkg").mkdir(parents=True)
    (repo / "node_modules" / "pkg" / "index.js").write_text("module.exports = 1\n", "utf-8")
    (repo / ".env.local").write_text("SECRET=1\n", "utf-8")
    sh(repo, "fetch", "-q", "origin")
    return repo, remote


def scenario(repo: Path, **overrides) -> dict:
    steps_ = [
        {"id": "branch", "type": "git", "title": "Ветка", "config": {"action": "prepare", "branch": "feature/demo-task"}},
        {"id": "develop", "type": "agent", "title": "Разработка", "max_visits": 4,
         "config": {"prompt": "Сделай: {{input.text}}", "session": "continue",
                    "verdicts": {"accepted": "✅", "question": "❓"}},
         "on": {"question": "@ask"}},
        {"id": "approve", "type": "approval", "title": "Проверка", "config": {"title": "Проверьте", "body": "{{steps.develop.output}}"},
         "on": {"approved": "push", "rework": "develop"}},
        {"id": "push", "type": "git", "title": "Push", "config": {"action": "push"}},
        {"id": "merge", "type": "git", "title": "Merge", "config": {"action": "merge", "target": "test"}},
        {"id": "note", "type": "notify", "title": "Готово", "config": {"text": "Готово: {{branch}}"}},
    ]
    data = {"name": "Тест", "project": {"cwd": str(repo), "base_branch": "prod", "remote": "origin",
                                        "protected_branches": ["prod"],
                                        "workspace": {"copy_files": [".env.local"], "link_dirs": ["node_modules"],
                                                      "install": "", "env": {}}},
            "steps": steps_}
    data.update(overrides)
    return data


class ModelTests(unittest.TestCase):
    def test_templates_are_valid(self):
        for key in templates.TEMPLATES:
            out = model.validate(templates.build(key))
            self.assertTrue(out["id"].startswith("sc_"))
            self.assertFalse(out["enabled"])

    def test_graph_errors_are_readable(self):
        base = {"name": "x", "steps": [{"id": "a", "type": "notify", "config": {"text": "hi"}, "on": {"done": "nowhere"}}]}
        with self.assertRaisesRegex(model.Invalid, "несуществующий шаг"):
            model.validate(base)
        dup = {"name": "x", "steps": [{"id": "a", "type": "notify", "config": {"text": "1"}},
                                      {"id": "a", "type": "notify", "config": {"text": "2"}}]}
        with self.assertRaisesRegex(model.Invalid, "повторяются"):
            model.validate(dup)
        merge = {"name": "x", "project": {"protected_branches": ["prod"]},
                 "steps": [{"id": "m", "type": "git", "config": {"action": "merge", "target": "prod"}}]}
        with self.assertRaisesRegex(model.Invalid, "защищена"):
            model.validate(merge)
        stand = {"name": "x", "steps": [{"id": "a", "type": "agent", "config": {"prompt": "p", "stand": True}}]}
        with self.assertRaisesRegex(model.Invalid, "стенд не настроен"):
            model.validate(stand)

    def test_enabled_without_trigger_is_off(self):
        out = model.validate({"name": "x", "enabled": True, "steps": [{"id": "a", "type": "notify", "config": {"text": "1"}}]})
        self.assertFalse(out["enabled"])

    def test_conditions(self):
        ctx = {"issue": {"state": "Todo", "identifier": "SL-1", "labels": ["Bug"]}, "steps": {"t": {"data": {"kind": "fix"}}},
               "run": {"visits": {"develop": 2}}}
        self.assertTrue(model.evaluate("issue.state == 'todo'", ctx))
        self.assertTrue(model.evaluate("'Bug' in issue.labels and steps.t.data.kind == 'fix'", ctx))
        self.assertFalse(model.evaluate("run.visits.develop >= 3", ctx))
        self.assertTrue(model.evaluate("not steps.missing.data.x", ctx))
        with tempfile.TemporaryDirectory() as root:
            Path(root, "docs", "specs").mkdir(parents=True)
            Path(root, "docs", "specs", "SL-1-demo.md").write_text("x")
            self.assertTrue(model.evaluate("files('docs/specs/' + issue.identifier + '-*.md')", ctx, root))
            self.assertFalse(model.evaluate("files('../*')", ctx, root))
        for bad in ("__import__('os')", "issue.__class__", "open('x')", "[x for x in y]", "lambda: 1"):
            with self.assertRaises(model.Invalid):
                model.check_condition(bad)

    def test_render(self):
        ctx = {"issue": {"identifier": "SL-1", "labels": ["a", "b"]}, "steps": {}}
        self.assertEqual(model.render("{{issue.identifier}}: {{issue.labels}} {{steps.x.output}}!", ctx), "SL-1: a, b !")


class GitflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo, self.remote = make_repo(self.root)
        self.logs = []

    def prepare(self, branch="feature/demo", existing=None, install=""):
        work = self.root / "ws" / "demo"
        result = gitflow.prepare(str(self.repo), str(work), remote="origin", base="prod", branch=branch, existing=existing,
                                 copy_files=[".env.local"], link_dirs=["node_modules"], install=install, env={},
                                 log=self.logs.append)
        return work, result

    def commit(self, work, name="feature.txt", text="feature\n", message="feature"):
        Path(work, name).write_text(text, "utf-8")
        sh(work, "add", name)
        sh(work, "commit", "-qm", message)

    def test_prepare_publish_merge_and_cleanup_keep_main_dependencies(self):
        work, result = self.prepare()
        self.assertEqual(result["branch"], "feature/demo")
        self.assertTrue((work / "node_modules" / "pkg" / "index.js").exists())
        self.assertTrue((work / ".env.local").exists())
        self.assertEqual(sh(work, "status", "--porcelain"), "", "linked and copied files must be excluded")
        self.commit(work)
        pushed = gitflow.push(work, remote="origin", branch="feature/demo", protected=["prod"])
        self.assertFalse(pushed["forced"])
        self.assertIn("feature/demo", sh(self.repo, "ls-remote", "--heads", "origin"))
        merged = gitflow.merge(str(self.repo), str(self.root / "ws" / "_merge"), remote="origin", branch="feature/demo",
                               target="test", protected=["prod"], log=self.logs.append)
        self.assertEqual(merged["conflicts"], [])
        test_tree = subprocess.run(["git", "--git-dir", str(self.remote), "ls-tree", "--name-only", "test"],
                                   capture_output=True, text=True, check=True).stdout
        self.assertIn("feature.txt", test_tree)
        again = gitflow.merge(str(self.repo), str(self.root / "ws" / "_merge"), remote="origin", branch="feature/demo",
                              target="test", protected=["prod"], log=self.logs.append)
        self.assertTrue(again["already"])
        gitflow.remove_worktree(self.repo, work, ["node_modules"])
        self.assertFalse(work.exists())
        self.assertTrue((self.repo / "node_modules" / "pkg" / "index.js").exists(), "main node_modules must survive")
        self.assertTrue(gitflow.local_exists(self.repo, "feature/demo"))

    def test_rewritten_history_is_pushed_with_lease(self):
        work, _ = self.prepare()
        self.commit(work, "a.txt", "a\n", "a")
        self.commit(work, "b.txt", "b\n", "b")
        gitflow.push(work, remote="origin", branch="feature/demo", protected=[])
        sh(work, "reset", "--soft", "HEAD~2")
        sh(work, "commit", "-qm", "squashed")
        result = gitflow.push(work, remote="origin", branch="feature/demo", protected=[])
        self.assertTrue(result["forced"])
        self.assertEqual(gitflow.remote_sha(self.repo, "origin", "feature/demo"), gitflow.head(work))

    def test_conflict_publishes_nothing(self):
        work, _ = self.prepare()
        self.commit(work, "app.txt", "from feature\n", "feature edit")
        gitflow.push(work, remote="origin", branch="feature/demo", protected=[])
        other = self.root / "other"
        subprocess.run(["git", "clone", "-q", "-b", "test", str(self.remote), str(other)], check=True)
        sh(other, "config", "user.name", "T")
        sh(other, "config", "user.email", "t@e.com")
        Path(other, "app.txt").write_text("from test\n", "utf-8")
        sh(other, "commit", "-qam", "test edit")
        sh(other, "push", "-q", "origin", "test")
        before = gitflow.remote_sha(self.repo, "origin", "test")
        merged = gitflow.merge(str(self.repo), str(self.root / "ws" / "_merge"), remote="origin", branch="feature/demo",
                               target="test", protected=[], log=self.logs.append)
        self.assertEqual(merged["conflicts"], ["app.txt"])
        self.assertEqual(gitflow.remote_sha(self.repo, "origin", "test"), before)
        self.assertFalse((self.root / "ws" / "_merge").exists())

    def test_protected_and_agent_push_is_blocked(self):
        work, _ = self.prepare()
        with self.assertRaises(gitflow.GitError):
            gitflow.push(work, remote="origin", branch="prod", protected=["prod"])
        with self.assertRaises(gitflow.GitError):
            gitflow.merge(str(self.repo), str(self.root / "m"), remote="origin", branch="feature/demo", target="prod",
                          protected=["prod"], log=self.logs.append)
        self.commit(work)
        env = {**os.environ, **gitflow.agent_git_env("origin")}
        proc = subprocess.run(["git", "push", "origin", "HEAD:refs/heads/feature/demo"], cwd=work, env=env,
                              capture_output=True, text=True)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIsNone(gitflow.remote_sha(self.repo, "origin", "feature/demo"))

    def test_existing_issue_branch_is_found_and_reused(self):
        sh(self.repo, "branch", "fix/SL-42-old-bug", "origin/prod")
        sh(self.repo, "push", "-q", "origin", "fix/SL-42-old-bug")
        sh(self.repo, "branch", "-D", "fix/SL-42-old-bug")
        sh(self.repo, "fetch", "-q", "origin")
        found = gitflow.find_issue_branch(self.repo, "origin", "SL-42")
        self.assertEqual(found, "fix/SL-42-old-bug")
        self.assertIsNone(gitflow.find_issue_branch(self.repo, "origin", "SL-4"))
        work, result = self.prepare(branch="feature/SL-42-new", existing=found)
        self.assertEqual(result["branch"], "fix/SL-42-old-bug")
        self.assertTrue(result["existing"])

    def test_detach_and_attach(self):
        work, _ = self.prepare()
        self.commit(work)
        gitflow.detach(work)
        self.assertIsNone(gitflow.current_branch(work))
        self.assertIsNone(gitflow.worktree_of(self.repo, "feature/demo"))
        gitflow.attach(work, "feature/demo")
        self.assertEqual(gitflow.current_branch(work), "feature/demo")

    def test_base_worktree_follows_remote_base(self):
        base = self.root / "ws" / "_base"
        first = gitflow.base_worktree(str(self.repo), str(base), "origin", "prod")
        self.assertIsNone(gitflow.current_branch(base))
        other = self.root / "pusher"
        subprocess.run(["git", "clone", "-q", "-b", "prod", str(self.remote), str(other)], check=True)
        sh(other, "config", "user.name", "T")
        sh(other, "config", "user.email", "t@e.com")
        Path(other, "new.txt").write_text("n\n", "utf-8")
        sh(other, "add", "new.txt")
        sh(other, "commit", "-qm", "new on prod")
        sh(other, "push", "-q", "origin", "prod")
        Path(base, "stray.txt").write_text("x", "utf-8")
        second = gitflow.base_worktree(str(self.repo), str(base), "origin", "prod")
        self.assertNotEqual(first, second)
        self.assertTrue((base / "new.txt").exists())
        self.assertFalse((base / "stray.txt").exists())
        gitflow.remove_worktree(self.repo, base, [])
        self.assertFalse(base.exists())

    def test_install_never_runs_through_link(self):
        work, _ = self.prepare()
        gitflow.remove_worktree(self.repo, work, ["node_modules"])
        sh(self.repo, "checkout", "-qb", "lock-change")
        (self.repo / "package-lock.json").write_text('{"lock": 2}\n', "utf-8")
        sh(self.repo, "commit", "-qam", "lock")
        sh(self.repo, "push", "-q", "origin", "lock-change")
        sh(self.repo, "checkout", "-q", "prod")
        marker = "install-ran.txt"
        command = f"echo ok> {marker}" if os.name == "nt" else f"echo ok > {marker}"
        work, result = self.prepare(branch="feature/other", existing="lock-change", install=command)
        self.assertTrue(result["installed"])
        self.assertTrue((work / marker).exists())
        self.assertFalse((work / "node_modules").exists(), "installer must not see the linked folder")
        self.assertTrue((self.repo / "node_modules" / "pkg" / "index.js").exists())


class FakeWorker:
    """Minimal stand-in for runner.Worker used by steps.run_turn."""

    def __init__(self, replies):
        self.items, self.busy, self.perms = [], False, {}
        self.queue = asyncio.Queue()
        self.replies = replies
        self.task = asyncio.get_running_loop().create_future()

    def send(self, text):
        self.items.append({"kind": "user", "id": f"u{len(self.items)}", "text": text})
        reply = self.replies.pop(0) if self.replies else "Вердикт: ✅ готово"
        self.items.append({"kind": "text", "id": f"t{len(self.items)}", "text": reply})
        self.items.append({"kind": "result", "id": f"r{len(self.items)}", "is_error": False,
                           "usage": {"input_tokens": 10, "output_tokens": 5}})


class EngineTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.repo, self.remote = make_repo(self.root)
        self.data = self.root / "data"
        self.data.mkdir()
        self.cfg = SimpleNamespace(data_dir=self.data, path_allowed=lambda p: True)
        self.mgr = SimpleNamespace(publish_all=Mock(), prefs=Mock(), session_overrides={}, workers={},
                                   bind_default=Mock(), stop=AsyncMock(), limits_by={}, account_for=Mock())
        self.agent_calls = []
        self.replies = {}
        self.engine = self.new_engine()
        self.patches = [patch.object(engine_mod.linear, "configured", return_value=False),
                        patch.object(steps.linear, "configured", return_value=False)]
        for p in self.patches:
            p.start()

    async def asyncTearDown(self):
        await self.engine.shutdown()
        for p in self.patches:
            p.stop()
        for path in self.data.glob("workspaces/scenarios/*/*"):
            gitflow.remove_worktree(self.repo, path, ["node_modules"])
        self.temp.cleanup()

    def new_engine(self):
        eng = Scenarios(self.cfg, self.mgr)
        self.mgr.send = AsyncMock(side_effect=self.fake_send)
        return eng

    async def fake_send(self, sid, text, cwd):
        worker = self.mgr.workers.get(sid)
        if worker is None:
            worker = self.mgr.workers[sid] = FakeWorker(self.replies.setdefault(sid, []))
        self.agent_calls.append({"sid": sid, "text": text, "cwd": cwd})
        if "Сделай" in text and Path(cwd).is_dir() and (Path(cwd) / ".git").is_file():
            Path(cwd, f"change{len(self.agent_calls)}.txt").write_text("x\n", "utf-8")
            sh(cwd, "add", "-A")
            sh(cwd, "commit", "-qm", f"change {len(self.agent_calls)}")
        worker.send(text)

    async def wait_for(self, predicate, timeout=20.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return
            await asyncio.sleep(0.05)
        raise AssertionError("timeout")

    async def start(self, data=None, text="добавить кнопку"):
        sc = self.engine.create(data=data or scenario(self.repo))
        self.engine.start_loop()
        run = await self.engine.start(sc["id"], text=text)
        return sc, run

    async def test_full_flow_with_rework_and_publication(self):
        sc, run = await self.start()
        await self.wait_for(lambda: (run.get("wait") or {}).get("kind") == "approval")
        self.assertTrue(run["attention"])
        self.assertIsNone(gitflow.current_branch(run["workspace"]), "branch must be released for the user")
        overrides = self.mgr.session_overrides[run["sessions"]["develop"]]
        deny = json.loads(overrides["settings"])["permissions"]["deny"]
        self.assertIn("Bash(git push:*)", deny)
        self.assertIn("AskUserQuestion", deny)
        self.assertEqual(overrides["env"]["GIT_CONFIG_VALUE_0"], gitflow.BLOCKED_PUSH)
        self.mgr.prefs.set.assert_called_with(run["sessions"]["develop"], mode="bypassPermissions", model="sonnet", effort="high")
        with self.assertRaises(model.Invalid):
            await self.engine.act(run["id"], "rework", "")
        await self.engine.act(run["id"], "rework", "Кнопка должна быть синей")
        await self.wait_for(lambda: (run.get("wait") or {}).get("kind") == "approval" and run["visits"].get("develop") == 2)
        follow = self.agent_calls[-1]
        self.assertEqual(follow["sid"], run["sessions"]["develop"], "continue reuses the session")
        self.assertIn("Кнопка должна быть синей", follow["text"])
        await self.engine.act(run["id"], "approve")
        await self.wait_for(lambda: run["status"] == "done")
        self.assertIn("feature/demo-task", sh(self.repo, "ls-remote", "--heads", "origin"))
        log = subprocess.run(["git", "--git-dir", str(self.remote), "log", "--format=%s", "test"], capture_output=True,
                             text=True, check=True).stdout
        self.assertIn("Merge remote-tracking branch 'origin/feature/demo-task' into test", log)
        self.assertIsNone(run["workspace"])
        self.assertTrue((self.repo / "node_modules" / "pkg" / "index.js").exists())
        self.assertEqual([s["step"] for s in run["steps"]][-4:], ["approve", "push", "merge", "note"])

    async def test_question_goes_to_user_and_answer_returns_to_same_session(self):
        sc = self.engine.create(data=scenario(self.repo))
        self.engine.start_loop()
        self.engine_answer_sid = None
        original = self.fake_send

        async def send(sid, text, cwd):
            if sid not in self.replies:
                self.replies[sid] = ["Вердикт: ❓ нужен ответ\n1. Какой цвет?", "Вердикт: ✅ готово"]
            await original(sid, text, cwd)
        self.mgr.send = AsyncMock(side_effect=send)
        run = await self.engine.start(sc["id"], text="кнопка")
        await self.wait_for(lambda: (run.get("wait") or {}).get("kind") == "ask")
        self.assertIn("Какой цвет", run["wait"]["text"])
        self.assertIn("answer", run["wait"]["actions"])
        await self.engine.act(run["id"], "answer", "Синий")
        await self.wait_for(lambda: (run.get("wait") or {}).get("kind") == "approval")
        self.assertIn("Синий", self.agent_calls[-1]["text"])
        self.assertEqual(self.agent_calls[-1]["sid"], self.agent_calls[0]["sid"])

    async def test_restart_keeps_waiting_and_resumes(self):
        sc, run = await self.start()
        await self.wait_for(lambda: (run.get("wait") or {}).get("kind") == "approval")
        await self.engine.shutdown()
        self.engine = self.new_engine()
        restored = self.engine.run(run["id"])
        self.engine.start_loop()
        await self.wait_for(lambda: (restored.get("wait") or {}).get("kind") == "approval")
        self.assertEqual(restored["status"], "waiting")
        await self.engine.act(restored["id"], "approve")
        await self.wait_for(lambda: restored["status"] == "done")

    async def test_cancel_stops_and_cleans_up(self):
        sc, run = await self.start()
        await self.wait_for(lambda: (run.get("wait") or {}).get("kind") == "approval")
        work = run["workspace"]
        await self.engine.act(run["id"], "cancel")
        self.assertEqual(run["status"], "cancelled")
        self.assertFalse(Path(work).exists())
        self.assertIsNone(run.get("wait"))
        with self.assertRaises(model.Invalid):
            await self.engine.act(run["id"], "approve")

    async def test_visit_limit_asks_user(self):
        data = scenario(self.repo)
        data["steps"][1]["max_visits"] = 1
        sc, run = await self.start(data)
        await self.wait_for(lambda: (run.get("wait") or {}).get("kind") == "approval")
        await self.engine.act(run["id"], "rework", "ещё")
        await self.wait_for(lambda: (run.get("wait") or {}).get("kind") == "visits")
        await self.engine.act(run["id"], "more")
        await self.wait_for(lambda: (run.get("wait") or {}).get("kind") == "approval" and run["visits"]["develop"] == 2)

    async def test_when_false_skips_step_and_error_waits(self):
        data = scenario(self.repo)
        data["steps"][1]["when"] = "input.text == 'never'"
        data["steps"][3]["config"].update(action="merge", target="test")  # merge before push → error → ask
        sc, run = await self.start(data)
        await self.wait_for(lambda: (run.get("wait") or {}).get("kind") == "approval")
        self.assertEqual(run["steps"][1]["status"], "skipped")
        await self.engine.act(run["id"], "approve")
        await self.wait_for(lambda: (run.get("wait") or {}).get("kind") == "ask")
        self.assertIn("не опубликована", run["wait"]["text"])
        await self.engine.act(run["id"], "skip")
        # The next merge step still has nothing published to merge.
        await self.wait_for(lambda: (run.get("wait") or {}).get("kind") == "ask" and run["current"] == "merge")
        await self.engine.act(run["id"], "skip")
        await self.wait_for(lambda: run["status"] == "done")
        self.assertEqual(run["steps"][-1]["step"], "note")

    async def test_parallel_limit_queues_runs(self):
        data = scenario(self.repo)
        data["steps"] = [{"id": "w", "type": "command", "config": {"run": "python -c \"import time; time.sleep(1.5)\"",
                                                                    "cwd": "project"}}]
        sc = self.engine.create(data=data)
        self.engine.start_loop()
        first = await self.engine.start(sc["id"], text="1")
        second = await self.engine.start(sc["id"], text="2")
        await self.wait_for(lambda: first["status"] == "running")
        self.assertEqual(second["status"], "queued")
        await self.wait_for(lambda: first["status"] in engine_mod.TERMINAL and second["status"] in engine_mod.TERMINAL)
        self.assertEqual((first["status"], second["status"]), ("done", "done"))

    async def test_same_tree_guard_restores_branch(self):
        data = scenario(self.repo)
        data["steps"] = [data["steps"][0],
                         {"id": "squash", "type": "agent", "config": {"prompt": "Сделай склейку", "guard": "same_tree"}}]
        sc, run = await self.start(data)
        await self.wait_for(lambda: (run.get("wait") or {}).get("kind") == "ask")
        self.assertIn("отличается от снимка", run["wait"]["text"])
        snapshot = run["steps"][-1]["data"]["snapshot"]
        self.assertEqual(gitflow.head(run["workspace"]), snapshot)


class PollTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.repo, _ = make_repo(self.root)
        self.cfg = SimpleNamespace(data_dir=self.root / "data", path_allowed=lambda p: True)
        self.mgr = SimpleNamespace(publish_all=Mock(), prefs=Mock(), session_overrides={}, workers={}, bind_default=Mock(),
                                   stop=AsyncMock(), send=AsyncMock(), limits_by={})
        self.engine = Scenarios(self.cfg, self.mgr)
        data = scenario(self.repo, trigger={"kind": "linear_issues", "team": "SL", "states": ["Todo"], "interval": 1})
        data["steps"] = [{"id": "w", "type": "approval", "config": {"title": "ждём"}}]
        self.sc = self.engine.create(data=data)
        self.engine.update(self.sc["id"], {**self.sc, "enabled": True})
        self.issue = {"id": "i1", "identifier": "SL-1", "title": "Задача", "state": "Todo", "team": "SL", "labels": [],
                      "updated_at": "2026-12-05T00:00:00Z", "description": "", "url": "", "comments": "", "comment_list": []}

    async def asyncTearDown(self):
        await self.engine.shutdown()
        self.temp.cleanup()

    async def poll(self):
        self.engine.poll_state[self.sc["id"]]["last_poll"] = None
        await self.engine._poll_triggers()

    async def test_issue_is_taken_once_and_retaken_after_state_change(self):
        L = engine_mod.linear
        with patch.object(L, "find_issues", return_value=[dict(self.issue)]), \
                patch.object(L, "issue", side_effect=lambda ref, comments=40: dict(self.issue)), \
                patch.object(L, "configured", return_value=False):
            await self.poll()
            runs = list(self.engine.runs.values())
            self.assertEqual(len(runs), 1)
            await self.poll()
            self.assertEqual(len(self.engine.runs), 1, "active run must not be duplicated")
            await self.engine.cancel(runs[0]["id"], "test")
            await self.poll()
            self.assertEqual(len(self.engine.runs), 1, "same state after the run — not a new event")
            self.issue["state"] = "Test"
            await self.engine._remember_issue(runs[0])
            self.issue["state"] = "Todo"
            await self.poll()
            self.assertEqual(len(self.engine.runs), 2, "returned to Todo — taken again")

    async def test_poll_error_is_reported(self):
        with patch.object(engine_mod.linear, "find_issues", side_effect=engine_mod.linear.LinearError("нет ключа")):
            await self.poll()
        self.assertEqual(self.engine.list()["scenarios"][0]["status"]["error"], "нет ключа")


if __name__ == "__main__":
    unittest.main()
