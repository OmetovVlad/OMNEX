"""Офлайн-проверка определений агентов (субагенты Claude и роли Codex) на временных папках.

python scripts/test_agent_defs.py
Если установлен Codex CLI, дополнительно проверяет, что Codex видит созданную роль
(codex debug prompt-input с временным CODEX_HOME — без сети и без реальных папок).
"""
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import agent_defs as ad  # noqa: E402
from app.accounts import _directory_link, cli_binary  # noqa: E402

LEGACY_CLAUDE = """---
name: legacy
description: Старый агент
tools:
  - Read
  - Grep
hooks:
  PreToolUse:
    - matcher: Bash
      hooks:
        - type: command
          command: ./check.sh
color: blue
---

Ты старый агент.
"""

CONFIG = """# личные настройки
model = "gpt-5.5"

[agents.table_role]
description = "Роль из config.toml"
config_file = "agents/table.toml"

[projects.'D:\\Work\\trusted']
trust_level = "trusted"
"""


class AgentDefsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="webapp-agent-defs-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.claude = self.root / "claude" / "agents"
        self.codex = self.root / "codex"
        self.codex.mkdir()
        self.account = self.root / "accounts" / "x_test"
        self.account.mkdir(parents=True)
        self.project = self.root / "proj"
        self.project.mkdir()
        for name, value in (("CLAUDE_USER_DIR", self.claude), ("CODEX_HOME", self.codex),
                            ("codex_homes", lambda: [self.account])):
            p = patch.object(ad, name, value)
            p.start()
            self.addCleanup(p.stop)

    # ---------- Claude ----------

    def test_claude_create_edit_rename_delete(self):
        res = ad.save("claude", "user", None, "code-reviewer", "Проверяет код: ищет ошибки", "Ты ревьюер.\n",
                      {"tools": "Read, Grep, Bash(git *)", "model": "sonnet", "effort": "high",
                       "permissionMode": "plan", "background": True})
        path = Path(res["path"])
        self.assertEqual(path, self.claude / "code-reviewer.md")
        text = path.read_text("utf-8")
        self.assertTrue(text.startswith("---\nname: code-reviewer\ndescription: \"Проверяет код: ищет ошибки\"\n"))
        self.assertIn("tools: Read, Grep, Bash(git *)\n", text)
        try:  # frontmatter — корректный YAML
            import yaml
            meta = yaml.safe_load(text.split("---")[1])
            self.assertEqual((meta["tools"], meta["background"], meta["description"]),
                             ("Read, Grep, Bash(git *)", True, "Проверяет код: ищет ошибки"))
        except ImportError:
            pass
        self.assertIn("background: true", text)
        [agent] = ad.list_defs(None, "claude")
        self.assertEqual(agent["description"], "Проверяет код: ищет ошибки")
        self.assertEqual(agent["fields"], {"tools": "Read, Grep, Bash(git *)", "model": "sonnet", "effort": "high",
                                           "permissionMode": "plan", "background": True})
        self.assertEqual(agent["prompt"], "Ты ревьюер.\n")

        with self.assertRaises(ValueError):
            ad.save("claude", "user", None, "code-reviewer", "дубль", "x")
        with self.assertRaises(ValueError):
            ad.save("claude", "user", None, "Плохое Имя", "x", "x")
        with self.assertRaises(ValueError):
            ad.save("claude", "user", None, "a", "x", "x", {"permissionMode": "yolo"})
        with self.assertRaises(ValueError):
            ad.save("claude", "user", None, "a", "x", "x", {"unknownField": "1"})

        # переименование и снятие полей: background и effort убраны, модель изменена
        ad.save("claude", "user", None, "reviewer", "Новое описание", "Новый промпт",
                {"background": False, "effort": "", "model": "inherit"}, original="code-reviewer")
        self.assertFalse(path.exists())
        [agent] = ad.list_defs(None, "claude")
        self.assertEqual(agent["name"], "reviewer")
        self.assertEqual(agent["fields"], {"tools": "Read, Grep, Bash(git *)", "model": "inherit", "permissionMode": "plan"})
        with self.assertRaises(KeyError):
            ad.delete("claude", "user", None, "code-reviewer")
        ad.delete("claude", "user", None, "reviewer")
        self.assertEqual(ad.list_defs(None, "claude"), [])

    def test_claude_preserves_unknown_frontmatter(self):
        self.claude.mkdir(parents=True)
        (self.claude / "legacy-file.md").write_text(LEGACY_CLAUDE, "utf-8")
        [agent] = ad.list_defs(None, "claude")
        self.assertEqual(agent["fields"]["tools"], "Read, Grep")
        self.assertEqual(agent["extra"], ["hooks"])
        ad.save("claude", "user", None, "legacy", "Старый агент 2", "Новый промпт", {"model": "opus"}, original="legacy")
        text = (self.claude / "legacy-file.md").read_text("utf-8")  # имя не менялось — файл тот же
        self.assertIn("tools:\n  - Read\n  - Grep\n", text)
        self.assertIn("hooks:\n  PreToolUse:\n    - matcher: Bash\n", text)
        self.assertIn("        - type: command\n          command: ./check.sh\n", text)
        self.assertIn("color: blue\nmodel: opus\n---\n\nНовый промпт\n", text)

    def test_claude_project_scope_and_list_all(self):
        ad.save("claude", "project", str(self.project), "tester", "Пишет тесты", "Пиши тесты.")
        self.assertTrue((self.project / ".claude" / "agents" / "tester.md").is_file())
        with self.assertRaises(ValueError):
            ad.save("claude", "project", None, "tester", "x", "x")
        all_ = ad.list_all([str(self.project), str(self.project), str(self.root)], "claude")
        self.assertEqual(all_["user"], [])
        self.assertEqual([(p["cwd"], [a["name"] for a in p["agents"]]) for p in all_["projects"]],
                         [(str(self.project), ["tester"])])

    # ---------- Codex ----------

    def test_codex_role_files(self):
        (self.codex / "config.toml").write_text(CONFIG, "utf-8")
        prompt = 'Только читай код.\nНе меняй файлы. Кавычки: """ и \\ тоже.\n'
        res = ad.save("codex", "user", None, "reviewer", "Ревью кода", prompt,
                      {"model": "gpt-5.5", "model_reasoning_effort": "high", "sandbox_mode": "read-only",
                       "nickname_candidates": "Ann, Bob Smith"})
        path = self.codex / "agents" / "reviewer.toml"
        self.assertEqual(Path(res["path"]), path)
        data = tomllib.loads(path.read_text("utf-8"))
        self.assertEqual(data, {"name": "reviewer", "description": "Ревью кода", "model": "gpt-5.5",
                                "model_reasoning_effort": "high", "sandbox_mode": "read-only",
                                "nickname_candidates": ["Ann", "Bob Smith"], "developer_instructions": prompt})
        # папка agents аккаунта — ссылка на системную
        self.assertTrue(_directory_link(self.account / "agents"))
        self.assertTrue((self.account / "agents" / "reviewer.toml").is_file())

        roles = ad.list_defs(None, "codex")
        self.assertEqual([(r["name"], r["readOnly"], r["source"]) for r in roles],
                         [("reviewer", False, "file"), ("table_role", True, "config")])
        self.assertEqual(roles[0]["prompt"], prompt)
        self.assertEqual(roles[0]["fields"]["nickname_candidates"], ["Ann", "Bob Smith"])

        for bad in ({"nickname_candidates": "Иван"}, {"nickname_candidates": "Ann, ann"}, {"sandbox_mode": "all"},
                    {"approval_policy": "never"}):
            with self.assertRaises(ValueError):
                ad.save("codex", "user", None, "x", "x", "x", bad)
        with self.assertRaises(ValueError):
            ad.save("codex", "user", None, "table_role", "x", "x")

        # правка сохраняет неизвестные ключи и комментарии, пустые поля удаляются
        path.write_text("# моя роль\n" + path.read_text("utf-8") + "\n[features]\nshell_tool = false\n", "utf-8")
        ad.save("codex", "user", None, "reviewer", "Ревью 2", "Коротко.", {"sandbox_mode": "", "nickname_candidates": []},
                original="reviewer")
        text = path.read_text("utf-8")
        self.assertTrue(text.startswith("# моя роль\n"))
        data = tomllib.loads(text)
        self.assertEqual(data["features"], {"shell_tool": False})
        self.assertNotIn("sandbox_mode", data)
        self.assertNotIn("nickname_candidates", data)
        self.assertEqual(data["developer_instructions"], "Коротко.\n")

        ad.save("codex", "user", None, "code_reviewer", "Ревью 3", "x", {}, original="reviewer")
        self.assertFalse(path.exists())
        self.assertEqual(tomllib.loads((self.codex / "agents" / "code_reviewer.toml").read_text("utf-8"))["name"],
                         "code_reviewer")
        ad.delete("codex", "user", None, "code_reviewer")
        with self.assertRaises(KeyError):
            ad.delete("codex", "user", None, "table_role")  # роль из config.toml не удаляем

    def test_codex_broken_file_and_project_trust(self):
        agents = self.codex / "agents"
        agents.mkdir()
        (agents / "broken.toml").write_text('name = "broken"\ndescription = "x\n', "utf-8")
        (agents / "half.toml").write_text('name = "half"\ndescription = "без инструкций"\n', "utf-8")
        roles = {r["name"]: r for r in ad.list_defs(None, "codex")}
        self.assertIn("не читается", roles["broken"]["error"])
        self.assertIn("developer_instructions", roles["half"]["error"])
        # без config.toml проект не доверен
        ad.save("codex", "project", str(self.project), "local_role", "Роль проекта", "x")
        self.assertTrue((self.project / ".codex" / "agents" / "local_role.toml").is_file())
        [proj] = ad.list_all([str(self.project)], "codex")["projects"]
        self.assertFalse(proj["trusted"])
        names = [r["name"] for r in ad.session_roles(str(self.project))]
        self.assertEqual(names, ["explorer", "worker"])  # битые и недоверенные не предлагаем
        (self.codex / "config.toml").write_text(f"[projects.'{self.project}']\ntrust_level = \"trusted\"\n", "utf-8")
        self.assertTrue(ad.trusted(str(self.project / "sub")))
        self.assertEqual([r["name"] for r in ad.session_roles(str(self.project))], ["local_role", "explorer", "worker"])

    def test_codex_settings(self):
        self.assertEqual(ad.codex_settings(), {"enabled": True, "max_threads": None, "max_depth": None, "accounts": 1})
        config = self.codex / "config.toml"
        config.write_text(CONFIG + "\n[agents]\nmax_threads = 3\n", "utf-8")
        self.assertEqual(ad.codex_settings()["max_threads"], 3)
        synced = []
        with patch.object(ad, "sync_config", lambda: synced.append(1)):
            res = ad.save_codex_settings(False, 6, 2)
        self.assertTrue(synced)
        self.assertEqual(res, {"enabled": False, "max_threads": 6, "max_depth": 2, "accounts": 1})
        text = config.read_text("utf-8")
        data = tomllib.loads(text)
        self.assertEqual(data["agents"]["table_role"]["description"], "Роль из config.toml")
        self.assertEqual({k: v for k, v in data["agents"].items() if k != "table_role"},
                         {"enabled": False, "max_concurrent_threads_per_session": 6, "max_depth": 2})
        self.assertTrue(text.startswith("# личные настройки\n"))
        ad.save_codex_settings(True, None, None)
        data = tomllib.loads(config.read_text("utf-8"))
        self.assertEqual(list(data["agents"]), ["table_role"])
        self.assertEqual(data["model"], "gpt-5.5")
        # только [agents.x] без заголовка [agents]
        config.write_text(CONFIG, "utf-8")
        ad.save_codex_settings(True, 4, None)
        data = tomllib.loads(config.read_text("utf-8"))
        self.assertEqual(data["agents"]["max_concurrent_threads_per_session"], 4)
        self.assertEqual(data["agents"]["table_role"]["config_file"], "agents/table.toml")
        with self.assertRaises(ValueError):
            ad.save_codex_settings(True, 0, None)
        config.write_text("broken = [", "utf-8")
        with self.assertRaises(ValueError):
            ad.save_codex_settings(True, None, None)
        self.assertEqual(config.read_text("utf-8"), "broken = [")

    def test_codex_cli_sees_role(self):
        try:
            binary = cli_binary("codex")
        except ValueError:
            self.skipTest("Codex CLI не установлен")
        ad.save("codex", "user", None, "zz_probe_role", "Проверочная роль WebApp", "Ничего не делай.",
                {"model_reasoning_effort": "low", "nickname_candidates": ["Probe"]})
        env = {**os.environ, "CODEX_HOME": str(self.account)}  # аккаунт видит роль через ссылку agents
        out = subprocess.run([binary, "debug", "prompt-input", "hi"], cwd=self.project, env=env, capture_output=True,
                             timeout=90, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.assertEqual(out.returncode, 0, out.stderr.decode("utf-8", "replace")[-500:])
        self.assertIn("zz_probe_role: {", out.stdout.decode("utf-8", "replace"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
