"""Offline checks: python -m unittest discover -s scripts -p test_agent_environment.py"""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app import codex, skills


class AgentEnvironmentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.enterContext(patch.object(codex, "cli_binary", return_value="codex"))
        for name, value in (("USER_DIR", self.root / "claude"),
                            ("CODEX_USER_DIR", self.root / "agents"),
                            ("CODEX_LEGACY_DIR", self.root / "legacy")):
            p = patch.object(skills, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_skill_crud_is_isolated_by_agent(self):
        for engine in ("claude", "codex"):
            for scope in ("user", "project"):
                skills.save_skill(scope, str(self.root), "review", engine, f"{engine} instructions", engine=engine)
            result = skills.list_all([str(self.root)], engine)
            self.assertEqual(result["user"][0]["description"], engine)
            self.assertEqual(result["projects"][0]["skills"][0]["description"], engine)
        skills.save_skill("project", str(self.root), "audit", "updated", "body", "review", "codex")
        skills.delete_skill("user", None, "review", "codex")
        self.assertEqual(skills.list_skills(None, "codex"), [])
        self.assertEqual(skills.list_skills(None, "claude")[0]["name"], "review")
        self.assertTrue((self.root / ".agents/skills/audit/SKILL.md").is_file())
        self.assertTrue((self.root / ".claude/skills/review/SKILL.md").is_file())

    def test_legacy_codex_skills_are_read_only(self):
        f = skills.CODEX_LEGACY_DIR / "legacy-skill/SKILL.md"
        f.parent.mkdir(parents=True)
        f.write_text('---\nname: legacy-skill\ndescription: legacy\n---\nbody', 'utf-8')
        self.assertTrue(skills.list_skills(None, "codex")[0]["readOnly"])

    def test_invalid_original_cannot_escape_skill_root(self):
        with self.assertRaises(ValueError):
            skills.save_skill("user", None, "review", "test", "body", "../../other", "codex")
        with self.assertRaises(ValueError):
            skills.list_skills(None, "unknown")

    def test_codex_modes_match_sandbox_flags(self):
        worker = codex.CodexWorker.__new__(codex.CodexWorker)
        worker.sid, worker.cwd, worker.data = "test", str(self.root), {}
        for mode, sandbox in (("plan", "read-only"), ("acceptEdits", "workspace-write"), ("default", "workspace-write")):
            worker.mgr = SimpleNamespace(prefs=SimpleNamespace(get=lambda _: {"mode": mode, "model": "default", "effort": None}))
            args = worker._args([])
            self.assertEqual(args[args.index("--sandbox") + 1], sandbox)
            self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", args)
            self.assertIn('approval_policy="never"', args)
        worker.mgr.prefs.get = lambda _: {"mode": "bypassPermissions", "model": "default", "effort": None}
        self.assertIn("--dangerously-bypass-approvals-and-sandbox", worker._args([]))

    def test_codex_caps_use_own_skills_and_configured_mcp(self):
        skills.save_skill("user", None, "own", "Codex", "body", engine="codex")
        skills.save_skill("user", None, "other", "Claude", "body")
        with patch.object(codex.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout=json.dumps([
            {"name": "docs", "enabled": True, "transport": {"type": "stdio"}},
            {"name": "off", "enabled": False, "transport": {"type": "http"}},
        ]))):
            caps = codex.capabilities(str(self.root), 4200)
        self.assertEqual([c["name"] for c in caps["commands"]], ["own"])
        self.assertEqual([s["status"] for s in caps["mcp"]], ["configured", "disabled"])
        self.assertEqual(caps["context"]["total"], 4200)
        self.assertIsNone(caps["context"]["percentage"])
        self.assertTrue(caps["supports_compact"])
        self.assertEqual(codex._tool_item({"type": "command_execution", "command": "pwd"})["name"], "Shell")


if __name__ == "__main__":
    unittest.main()
