"""Проект из нескольких папок: движки и инструменты видят все его папки.

Проверяются: add_dirs/--add-dir, скиллы и агенты по папкам, /caps, разрешения API-агента,
общая команда исполнителей у проекта и git-репозитории проекта.
"""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="project-folders-data-"))

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import agent_defs, codex, providers, skills
from app.config import Config, norm_path
from app.projects import Projects, extra_folders


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class ProjectFoldersBase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.projects_root = self.root / "Projects"
        self.data_dir = self.root / "data"
        self.alpha = self.projects_root / "alpha"
        self.beta = self.projects_root / "beta"
        self.gamma = self.projects_root / "gamma"
        for folder in (self.alpha, self.beta, self.gamma, self.data_dir):
            folder.mkdir(parents=True, exist_ok=True)
        self.cfg = SimpleNamespace(data_dir=self.data_dir, project_roots=(str(self.projects_root),),
                                   model=None, permission_mode="default")
        self.cfg.path_allowed = lambda path: Config.path_allowed(self.cfg, path)
        self.projects = Projects(self.cfg)
        self.project = self.projects.create("Alpha Project", [str(self.alpha), str(self.beta)])


class ExtraFoldersTests(unittest.TestCase):
    def test_returns_other_folders_without_cwd_and_duplicates(self):
        a, b, c = "/p/a", "/p/b", "/p/c"
        self.assertEqual(extra_folders([a, b, c], b), [a, c])
        self.assertEqual(extra_folders([a, b, a], a), [b])
        self.assertEqual(extra_folders([], a, "/uploads"), ["/uploads"])
        self.assertEqual(extra_folders([a, b], a, b, "/uploads"), [b, "/uploads"])
        # та же папка в другом виде — не дубль
        self.assertEqual(extra_folders(["/p/x/../a"], "/p/a"), [])

    def test_none_and_empty_paths_are_skipped(self):
        self.assertEqual(extra_folders([None, "", "/p/x"], "/p/a"), ["/p/x"])
        self.assertEqual(extra_folders(None, None), [])


class SkillsAcrossFoldersTests(ProjectFoldersBase):
    def test_project_skills_from_all_folders_and_user_scope(self):
        user = self.root / "user-skills"
        write(self.alpha / ".claude/skills/from-alpha/SKILL.md", "---\ndescription: A\n---\nBODY_A\n")
        write(self.beta / ".claude/skills/from-beta/SKILL.md", "---\ndescription: B\n---\nBODY_B\n")
        write(user / "from-user/SKILL.md", "---\ndescription: U\n---\nBODY_U\n")
        write(user / "from-beta/SKILL.md", "---\ndescription: User shadowed\n---\nUSER_BETA\n")
        with (patch("app.skills.USER_DIR", user), patch("app.skills.CODEX_USER_DIR", user / "codex-empty"),
              patch("app.skills.CODEX_LEGACY_DIR", user / "codex-empty")):
            # одна папка — только её проектные скиллы
            names = {s["name"] for s in skills.list_skills(str(self.alpha), "claude") if s["scope"] == "project"}
            self.assertEqual(names, {"from-alpha"})
            # все папки проекта — скиллы из каждой
            listed = skills.list_skills([str(self.alpha), str(self.beta)], "claude")
            project_names = {(s["name"], s["description"]) for s in listed if s["scope"] == "project"}
            self.assertEqual(project_names, {("from-alpha", "A"), ("from-beta", "B")})
            # простой чат (папок нет) — только личные
            self.assertEqual([s["name"] for s in skills.list_skills([], "claude") if s["scope"] == "project"], [])
            self.assertEqual({s["name"] for s in skills.list_skills([], "claude")}, {"from-user", "from-beta"})
            # API-скиллы: проект из второй папки важнее личного с тем же именем
            catalog = skills.api_skills([str(self.alpha), str(self.beta)], ["from-alpha", "from-beta"])
            self.assertEqual(set(catalog), {"from-alpha", "from-beta"})
            self.assertEqual(catalog["from-beta"]["body"].strip(), "BODY_B")
            self.assertEqual(catalog["from-beta"]["scope"], "project")
            self.assertEqual(catalog["from-alpha"]["body"].strip(), "BODY_A")
            # простой чат: проектного from-alpha нет
            self.assertEqual(set(skills.api_skills([], ["from-alpha", "from-beta"])), {"from-beta"})
            self.assertNotIn("from-alpha", skills.api_skills([], ["from-alpha"]))

    def test_duplicate_folders_are_read_once(self):
        write(self.alpha / ".claude/skills/one/SKILL.md", "---\ndescription: One\n---\nBODY\n")
        with patch("app.skills.USER_DIR", self.root / "empty"), patch("app.skills.CODEX_LEGACY_DIR", self.root / "empty"):
            listed = skills.list_skills([str(self.alpha), str(self.alpha / ".")], "claude")
        self.assertEqual([s["name"] for s in listed if s["scope"] == "project"], ["one"])


class AgentsAcrossFoldersTests(ProjectFoldersBase):
    def test_project_agents_from_all_folders(self):
        write(self.alpha / ".claude/agents/reviewer.md", "---\nname: reviewer\ndescription: Проверяет\n---\nPROMPT\n")
        write(self.beta / ".claude/agents/tester.md", "---\nname: tester\ndescription: Тестирует\n---\nPROMPT\n")
        with patch("app.agent_defs.CLAUDE_USER_DIR", self.root / "no-user-agents"):
            names_one = {a["name"] for a in agent_defs.list_defs(str(self.alpha), "claude") if a["scope"] == "project"}
            self.assertEqual(names_one, {"reviewer"})
            names_all = {a["name"] for a in agent_defs.list_defs([str(self.alpha), str(self.beta)], "claude")
                         if a["scope"] == "project"}
            self.assertEqual(names_all, {"reviewer", "tester"})
            self.assertEqual([a for a in agent_defs.list_defs([], "claude") if a["scope"] == "project"], [])

    def test_roles_from_all_folders(self):
        roles = agent_defs.session_roles([str(self.alpha), str(self.beta)])
        names = {r["name"] for r in roles}
        self.assertIn("explorer", names)  # встроенные не потерялись


class ManagerFoldersTests(ProjectFoldersBase):
    def setUp(self):
        super().setUp()
        from app.runner import Manager
        self.mgr = Manager(self.cfg)

    def chat(self, sid: str, folder: Path | None, project_id: str | None):
        return self.mgr.conversations.create(sid, str(folder) if folder else None, "claude", project_id=project_id)

    def test_chat_in_secondary_folder_sees_whole_project(self):
        self.chat("in-beta", self.beta, self.project["id"])
        folders = self.mgr.session_folders("in-beta")
        self.assertEqual(folders[0], str(self.beta))  # папка чата первая
        self.assertEqual(set(folders), {str(self.beta), str(self.alpha)})
        self.assertEqual(len(folders), 2)
        self.assertEqual(extra_folders(folders, str(self.beta)), [str(self.alpha)])
        self.assertEqual(list(self.mgr.session_skill_folders("in-beta")), list(folders))

    def test_simple_chat_has_only_its_workspace_for_skills(self):
        chat = self.chat("simple", None, None)
        cwd = chat.data["cwd"]
        self.assertEqual(self.mgr.session_folders("simple"), (cwd,))
        self.assertEqual(self.mgr.session_skill_folders("simple"), ())
        # чат с папкой без проекта видит проектные скиллы этой папки
        self.chat("with-folder", self.gamma, None)
        self.assertEqual(self.mgr.session_skill_folders("with-folder"), (str(self.gamma),))

    def test_codex_child_and_api_child_resolve_their_chat(self):
        chat = self.mgr.conversations.create("multi", str(self.beta), "codex", project_id=self.project["id"])
        codex_sid = chat.data["agents"]["codex"]["sid"]
        self.assertEqual(self.mgr.session_folders(codex_sid)[0], str(self.beta))
        self.assertEqual(set(self.mgr.session_folders(codex_sid)), {str(self.beta), str(self.alpha)})
        self.assertEqual(self.mgr.session_folders(chat.sid), self.mgr.session_folders(codex_sid))
        self.assertEqual(list(self.mgr.session_skill_folders(codex_sid)), list(self.mgr.session_folders(codex_sid)))


class CapabilitiesTests(ProjectFoldersBase):
    def test_codex_capabilities_collect_skills_from_all_folders(self):
        write(self.alpha / ".agents/skills/alpha-skill/SKILL.md", "---\ndescription: A\n---\nA\n")
        write(self.beta / ".agents/skills/beta-skill/SKILL.md", "---\ndescription: B\n---\nB\n")
        with (patch("app.codex.subprocess.run", return_value=SimpleNamespace(returncode=0, stdout="[]")) as run,
              patch.object(codex, "cli_binary", return_value="codex"),
              patch.object(codex, "CODEX_HOME", self.root / "codex-home"),
              patch("app.agent_defs.CODEX_HOME", self.root / "codex-home")):
            caps = codex.capabilities(str(self.beta), None, None, None, [str(self.alpha), str(self.beta)])
        names = {c["name"] for c in caps["commands"]}
        self.assertTrue({"alpha-skill", "beta-skill"} <= names)
        # subprocess всё равно запускается в рабочей папке чата
        self.assertEqual(Path(run.call_args.kwargs["cwd"]), self.beta)

    def test_codex_capabilities_simple_chat_has_only_user_skills(self):
        write(self.alpha / ".agents/skills/alpha-skill/SKILL.md", "---\ndescription: A\n---\nA\n")
        with (patch("app.codex.subprocess.run", return_value=SimpleNamespace(returncode=0, stdout="[]")),
              patch.object(codex, "cli_binary", return_value="codex"),
              patch.object(codex, "CODEX_HOME", self.root / "codex-home"),
              patch("app.agent_defs.CODEX_HOME", self.root / "codex-home")):
            caps = codex.capabilities(str(self.alpha), None, None, None, [])
        self.assertNotIn("alpha-skill", {c["name"] for c in caps["commands"]})

    def test_claude_caps_merge_skills_and_agents_from_other_folders(self):
        from app import runner
        write(self.alpha / ".claude/skills/alpha-skill/SKILL.md", "---\ndescription: A\n---\nA\n")
        write(self.beta / ".claude/agents/helper.md", "---\nname: helper\ndescription: Помогает\n---\nP\n")
        caps = {"commands": [{"name": "alpha-skill", "description": "A", "builtin": False}],
                "agents": [], "mcp": [], "context": {}}
        with (patch("app.skills.USER_DIR", self.root / "empty"), patch("app.skills.CODEX_LEGACY_DIR", self.root / "empty"),
              patch("app.agent_defs.CLAUDE_USER_DIR", self.root / "empty-agents")):
            merged = runner._merge_project_caps(caps, [str(self.alpha), str(self.beta)])
        self.assertEqual([c["name"] for c in merged["commands"]].count("alpha-skill"), 1)
        self.assertEqual([a["name"] for a in merged["agents"]], ["helper"])
        # у простого чата папок нет — ничего не добавляем
        self.assertEqual(runner._merge_project_caps({"commands": [], "agents": []}, []), {"commands": [], "agents": []})


class ApiWorkerFoldersTests(ProjectFoldersBase):
    def worker(self):
        worker = providers.ApiWorker.__new__(providers.ApiWorker)
        worker.mgr = SimpleNamespace(cfg=self.cfg, prefs=SimpleNamespace(get=lambda _: {"mode": "default"}))
        worker.sid = "api-sid"
        worker.always = set()
        return worker

    def test_read_and_edit_allowed_in_other_project_folder(self):
        worker = self.worker()
        folders = (str(self.beta), str(self.alpha))
        other_file = str(self.alpha / "note.txt")
        # чтение в другой папке проекта — без вопроса
        self.assertEqual(worker._decision("Read", {"file_path": other_file}, str(self.beta), folders), "allow")
        # файл вне проекта — спрашиваем
        outside = str(self.gamma / "x.txt")
        self.assertEqual(worker._decision("Read", {"file_path": outside}, str(self.beta), folders), "ask")
        # правка в другой папке проекта при acceptEdits — без вопроса
        worker.mgr.prefs = SimpleNamespace(get=lambda _: {"mode": "acceptEdits"})
        self.assertEqual(worker._decision("Write", {"file_path": other_file}, str(self.beta), folders), "allow")
        # без списка папок (простой чат) — другая папка уже вне проекта
        self.assertEqual(worker._decision("Read", {"file_path": other_file}, str(self.beta)), "ask")

    def test_system_prompt_lists_other_project_folders(self):
        prompt = providers.system_prompt(str(self.beta), None, "", "", (str(self.beta), str(self.alpha)))
        self.assertIn(str(self.alpha), prompt)
        self.assertIn("Другие папки", prompt)
        # в обычном случае строки про другие папки нет
        plain = providers.system_prompt(str(self.beta), None, "", "", (str(self.beta),))
        self.assertNotIn("Другие папки", plain)

    def test_api_worker_helpers(self):
        worker = self.worker()
        worker.mgr.session_folders = lambda sid: (str(self.beta), str(self.alpha))
        worker.mgr.session_skill_folders = lambda sid: [str(self.beta), str(self.alpha)]
        self.assertEqual(worker._folders(str(self.beta)), (str(self.beta), str(self.alpha)))
        # если папка чата не совпадает с первой — она всё равно первая
        self.assertEqual(worker._folders(str(self.alpha)), (str(self.alpha), str(self.beta)))
        self.assertEqual(worker._skill_folders(str(self.beta)), [str(self.beta), str(self.alpha)])
        # простой чат — пустой список папок для проектных скиллов
        simple = self.worker()
        simple.mgr.session_folders = lambda sid: ()
        simple.mgr.session_skill_folders = lambda sid: []
        self.assertEqual(simple._folders("/data/chats/x"), ("/data/chats/x",))
        self.assertEqual(simple._skill_folders("/data/chats/x"), [])


class CodexArgsTests(ProjectFoldersBase):
    def test_workspace_write_passes_add_dir_for_other_project_folders(self):
        worker = codex.CodexWorker.__new__(codex.CodexWorker)
        worker.cwd = str(self.beta)
        worker.sid = "codex-child"
        worker.data = {}
        (self.root / "codex-home").mkdir()
        worker.account = SimpleNamespace(home=self.root / "codex-home", command=lambda *a: ["codex"])
        worker.mgr = SimpleNamespace(
            prefs=SimpleNamespace(get=lambda _: {"mode": "default", "model": "default", "effort": "medium"}),
            session_folders=lambda sid: (str(self.beta), str(self.alpha)),
        )
        with patch("app.codex.webapp_mcp_args", return_value=[]), patch("app.codex.addons.codex_mcp", return_value=([], {})):
            args = worker._args([])
        added = [args[i + 1] for i, a in enumerate(args) if a == "--add-dir"]
        self.assertEqual(added, [str(self.alpha)])
        # в режиме планирования (только чтение) и bypass дополнительные папки не передаются
        for mode in ("plan", "bypassPermissions"):
            worker.mgr.prefs = SimpleNamespace(get=lambda _, m=mode: {"mode": m, "model": "default", "effort": "medium"})
            with patch("app.codex.webapp_mcp_args", return_value=[]), patch("app.codex.addons.codex_mcp", return_value=([], {})):
                args = worker._args([])
            self.assertNotIn("--add-dir", args)


class DelegationProjectTests(ProjectFoldersBase):
    def setUp(self):
        super().setUp()
        from app.delegation import Delegation, Team
        accounts = SimpleNamespace(
            require=lambda account: SimpleNamespace(engine="claude"),
            prepare=lambda account: None, require_ready=lambda *a: None)
        self.mgr = SimpleNamespace(cfg=self.cfg, accounts=accounts, projects=self.projects,
                                   workers={}, publish_all=lambda msg: None,
                                   codex_limits=SimpleNamespace(invalidate=lambda *_: None),
                                   prefs=SimpleNamespace(get=lambda _: {"mode": "default"}),
                                   agents=None)
        self.delegation = Delegation(self.mgr)
        self.team = Team(workers=[{"name": "reader", "account": "c", "model": "m", "access": "read_only"}])

    def test_team_is_shared_by_all_folders_of_project(self):
        self.delegation.save(str(self.alpha), self.team)
        self.assertEqual([w.name for w in self.delegation.team(str(self.alpha)).workers], ["reader"])
        self.assertEqual([w.name for w in self.delegation.team(str(self.beta)).workers], ["reader"])
        self.assertEqual(self.delegation._project(str(self.alpha)), self.delegation._project(str(self.beta)))
        self.assertTrue(self.delegation._project(str(self.alpha)).startswith("project:"))
        # папка вне проекта — своя команда
        self.assertEqual(self.delegation.team(str(self.gamma)).workers, [])
        self.assertEqual(self.delegation._project(str(self.gamma)), norm_path(str(self.gamma)))

    def test_legacy_folder_key_is_read_and_replaced_on_save(self):
        import json
        path = self.cfg.data_dir / "delegation.json"
        path.write_text(json.dumps({norm_path(str(self.alpha)): self.team.model_dump()["workers"]}), encoding="utf-8")
        from app.delegation import Delegation
        legacy = Delegation(self.mgr)
        self.assertEqual([w.name for w in legacy.team(str(self.alpha)).workers], ["reader"])
        # и для другой папки того же проекта старая команда тоже находится
        legacy.save(str(self.beta), self.team)
        saved = json.loads(path.read_text("utf-8"))
        self.assertNotIn(norm_path(str(self.alpha)), saved)
        self.assertIn(self.delegation._project(str(self.beta)), saved)

    def test_folders_helper_returns_all_project_folders(self):
        self.assertEqual(set(self.delegation._folders(str(self.alpha))), {str(self.alpha), str(self.beta)})
        self.assertEqual(self.delegation._folders(str(self.gamma)), [])


class GitReposEndpointTests(ProjectFoldersBase):
    def test_git_repos_expands_project_folders(self):
        from fastapi.testclient import TestClient
        from app import main
        from app.runner import Manager
        mgr = Manager(self.cfg)
        cfg = SimpleNamespace(**vars(self.cfg))
        with (patch.object(main, "mgr", mgr), patch.object(main, "cfg", cfg),
              patch("app.gitops.repos", return_value=[]) as repos):
            main.app.dependency_overrides[main.require_auth] = lambda: None
            try:
                client = TestClient(main.app)
                response = client.post("/api/git/repos", json={"paths": [str(self.beta)]})
            finally:
                main.app.dependency_overrides.clear()
        self.assertEqual(response.status_code, 200)
        sent = repos.call_args.args[1]
        self.assertEqual(sent[0], str(self.beta))
        self.assertIn(str(self.alpha), sent)


if __name__ == "__main__":
    unittest.main()
