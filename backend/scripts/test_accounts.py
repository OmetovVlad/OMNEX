"""Offline account checks: python -m unittest discover -s scripts -p test_accounts.py

No CLI process is started and the real ~/.claude, ~/.codex and data/ are never touched:
the shared CLI folders and the home folder are replaced with temporary directories.
"""
import asyncio
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import claude_agent_sdk as sdk
from app import accounts as acc
from app.accounts import Account, Accounts, remove_managed_directory, system_account
from app.codex import SubscriptionLimits
from app.config import Config
from app.providers import ApiWorker, model_list
from app.runner import Manager


def is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


class Sandbox(unittest.TestCase):
    """Temporary data folder, home folder and shared CLI folders (with Cyrillic and spaces)."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="webapp аккаунты ")
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.data, self.home = root / "data", root / "Домашняя папка"
        self.data.mkdir()
        self.shared = {"claude": self.home / ".claude", "codex": self.home / ".codex"}
        for path in self.shared.values():
            path.mkdir(parents=True)
        for p in (patch.dict(acc.SYSTEM_DIR, self.shared), patch("app.accounts.Path.home", return_value=self.home)):
            p.start()
            self.addCleanup(p.stop)


class MigrationTests(Sandbox):
    def test_env_profiles_limits_and_conversations_move_to_new_ids(self):
        env = self.data.parent / ".env"
        env.write_text("PROFILE_1_NAME=Основной\nPROFILE_1_DESKTOP=C:\\Desktop A\n"
                       "PROFILE_2_NAME=Второй\nPROFILE_2_TOKEN=secret-token\nPROFILE_2_EMAIL=second@example.com\n"
                       "PROFILE_3_NAME=Без токена\n", "utf-8")
        before = env.read_bytes()
        (self.data / "profiles.json").write_text(json.dumps(
            {"active": "2", "sessions": {"s1": "1", "s2": "2", "s3": "3"}}), "utf-8")
        (self.data / "limits.json").write_text(json.dumps({"1": {"windows": {"a": 1}}, "2": {"windows": {"b": 2}}}), "utf-8")
        (self.data / "conversations").mkdir()
        (self.data / "conversations" / "chat.json").write_text(json.dumps({"id": "chat", "profile": "2"}), "utf-8")

        store = Accounts(self.data, env)
        system, token = store.items["c_system"], store.items["c_legacy_2"]
        self.assertEqual((system.kind, system.name, system.desktop), ("system", "Основной", ("C:\\Desktop A",)))
        self.assertEqual((token.kind, token.name, token.token, token.email),
                         ("token", "Второй", "secret-token", "second@example.com"))
        self.assertEqual(len(store.items), 2, "профиль без токена не может работать и не переносится")
        self.assertEqual(store.defaults, {"claude": "c_legacy_2", "codex": None, "api": None})
        self.assertEqual(store.sessions, {"s1": "c_system", "s2": "c_legacy_2", "s3": "c_legacy_2"})
        limits = json.loads((self.data / "limits.json").read_text("utf-8"))
        self.assertEqual(limits, {"c_system": {"windows": {"a": 1}}, "c_legacy_2": {"windows": {"b": 2}}})
        chat = json.loads((self.data / "conversations" / "chat.json").read_text("utf-8"))
        self.assertEqual((chat["profile"], chat["accounts"]["claude"]), ("c_legacy_2", "c_legacy_2"))
        self.assertEqual(env.read_bytes(), before, ".env не меняется")

        # PROFILE_* are read only once: later changes of .env or profiles.json are ignored.
        env.write_text("PROFILE_4_TOKEN=other\n", "utf-8")
        (self.data / "profiles.json").write_text(json.dumps({"active": "1", "sessions": {}}), "utf-8")
        again = Accounts(self.data, env)
        self.assertEqual(set(again.items), {"c_system", "c_legacy_2"})
        self.assertEqual(again.defaults["claude"], "c_legacy_2")

    def test_old_single_account_limits(self):
        (self.data / "limits.json").write_text(json.dumps({"windows": {"five_hour": {}}, "updated": 1}), "utf-8")
        store = Accounts(self.data, None)
        self.assertIn("c_system", store.items)
        self.assertEqual(list(json.loads((self.data / "limits.json").read_text("utf-8"))), ["c_system"])

    def test_fresh_install_has_no_accounts_until_cli_is_found(self):
        store = Accounts(self.data, None)
        self.assertEqual(store.items, {})
        self.assertEqual(store.for_engine("codex").id, "x_system")


class ApiModelTests(Sandbox):
    def test_manual_model_survives_refresh_and_can_be_selected(self):
        model_id = "~vendor/model:free"
        store = Accounts(self.data)
        with patch("app.integrations.providers.fetch_models", return_value=[{"value": "catalog-model"}]) as fetch:
            account = asyncio.run(store.create_api("Provider", "https://provider.test/v1", "test-token"))
            store.set_api_model(account.id, f" {model_id} ", True)
            store.set_api_model(account.id, model_id, True)
            self.assertEqual(fetch.call_count, 1)

            restored = Accounts(self.data)
            asyncio.run(restored.refresh_api(account.id))
            models = next(a["models"] for a in restored.public()["accounts"] if a["id"] == account.id)
            self.assertEqual([m["value"] for m in models], ["catalog-model", model_id])
            self.assertTrue(models[1]["manual"])

            worker = ApiWorker.__new__(ApiWorker)
            worker.sid = "chat"
            worker.mgr = SimpleNamespace(prefs=SimpleNamespace(get=lambda _: {"model": model_id}))
            self.assertEqual(worker._model(restored.require(account.id))[0], model_id)

            fetch.return_value = [{"value": model_id, "displayName": "Catalog name", "vision": True}]
            asyncio.run(restored.refresh_api(account.id))
            self.assertEqual(model_list(restored.require(account.id)),
                             [{"value": model_id, "displayName": "Catalog name", "vision": True, "manual": True}])
            restored.set_api_model(account.id, model_id, False)
            self.assertEqual(model_list(restored.require(account.id)), fetch.return_value)

            fetch.return_value = [{"value": "catalog-model"}]
            restored.set_api_model(account.id, model_id, True)
            restored.set_api_model(account.id, model_id, False)
            asyncio.run(restored.refresh_api(account.id))
            self.assertEqual([m["value"] for m in model_list(Accounts(self.data).require(account.id))], ["catalog-model"])

    def test_api_provider_can_be_default(self):
        store = Accounts(self.data)
        with patch("app.integrations.providers.fetch_models", return_value=[{"value": "catalog-model"}]):
            first = asyncio.run(store.create_api("Tooken Club", "https://tooken.test/v1", "token-1"))
            second = asyncio.run(store.create_api("OpenRouter", "https://openrouter.ai/api/v1", "token-2"))
        # Первый добавленный провайдер становится основным, затем его можно сменить.
        self.assertEqual(store.defaults["api"], first.id)
        store.set_default("api", second.id)
        self.assertEqual(store.defaults["api"], second.id)
        public = store.public()
        self.assertEqual(public["defaultAccount"]["api"], second.id)
        self.assertTrue(next(a for a in public["accounts"] if a["id"] == second.id)["isDefault"])
        self.assertFalse(next(a for a in public["accounts"] if a["id"] == first.id)["isDefault"])
        self.assertEqual(Accounts(self.data).defaults["api"], second.id)

    def test_manual_model_rejects_invalid_ids_and_non_api_accounts(self):
        store = Accounts(self.data)
        with patch("app.integrations.providers.fetch_models", return_value=[{"value": "catalog-model"}]):
            account = asyncio.run(store.create_api("Provider", "https://provider.test/v1", "test-token"))
        for model_id in ("", "two words", "a\x00b", "default", "x" * 257):
            with self.subTest(model_id=model_id), self.assertRaises(ValueError):
                store.set_api_model(account.id, model_id, True)
        store.items["c_test"] = Account("c_test", "claude", "Claude", "system")
        with self.assertRaises(ValueError):
            store.set_api_model("c_test", "vendor/model", True)


class EnvTests(Sandbox):
    def test_env_for_every_kind(self):
        managed_claude = Account("c_1", "claude", "A", "managed", dir=str(self.data / "a"))
        managed_codex = Account("x_1", "codex", "B", "managed", dir=str(self.data / "b"))
        token = Account("c_2", "claude", "C", "token", token="secret-value")
        self.assertEqual(system_account("claude").env(), {})
        self.assertEqual(system_account("codex").env(), {})
        self.assertEqual(managed_claude.env(), {"CLAUDE_CONFIG_DIR": str(self.data / "a")})
        self.assertEqual(managed_codex.env(), {"CODEX_HOME": str(self.data / "b")})
        self.assertEqual(token.env(), {"CLAUDE_CODE_OAUTH_TOKEN": "secret-value"})
        self.assertNotIn("secret-value", repr(token), "токен не попадает в логи")

        inherited = {"CLAUDE_CODE_OAUTH_TOKEN": "leak", "CLAUDE_CONFIG_DIR": "elsewhere", "PROFILE_2_TOKEN": "x",
                     "OPENAI_API_KEY": "key", "CODEX_HOME": "other"}
        with patch.dict(os.environ, inherited):
            env = system_account("claude").process_env()
            self.assertFalse({"CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CONFIG_DIR", "PROFILE_2_TOKEN"} & env.keys())
            self.assertEqual(env["CODEX_HOME"], "other", "переменные другого движка не трогаем")
            self.assertEqual(managed_codex.process_env()["CODEX_HOME"], str(self.data / "b"))
            self.assertNotIn("OPENAI_API_KEY", managed_codex.process_env())
            # The SDK merges os.environ itself, so inherited overrides are cleared with empty values.
            sdk_env = managed_claude.sdk_env()
            self.assertEqual((sdk_env["CLAUDE_CODE_OAUTH_TOKEN"], sdk_env["CLAUDE_CONFIG_DIR"]),
                             ("", str(self.data / "a")))


class ManagedFolderTests(Sandbox):
    def setUp(self):
        super().setUp()
        (self.shared["claude"] / "projects" / "D--Проект").mkdir(parents=True)
        (self.shared["claude"] / "projects" / "D--Проект" / "chat.jsonl").write_text("{}", "utf-8")
        (self.shared["claude"] / "settings.json").write_text('{"model": "opus"}', "utf-8")
        (self.home / ".claude.json").write_text(json.dumps(
            {"oauthAccount": {"emailAddress": "me@example.com"}, "mcpServers": {"docs": {"command": "docs"}}}), "utf-8")
        (self.shared["codex"] / "sessions").mkdir()
        (self.shared["codex"] / "sessions" / "rollout-1.jsonl").write_text("{}", "utf-8")
        for name in ("auth.json", "state_5.sqlite", "state_5.sqlite-wal"):
            (self.shared["codex"] / name).write_text("private", "utf-8")
        self.store = Accounts(self.data, None)

    def test_claude_links_and_own_login_files(self):
        account = self.store.create("claude", "Рабочий")
        home = account.home
        self.assertEqual(home, self.data.resolve() / "accounts" / account.id)
        for name in acc.DIRECTORIES["claude"]:
            self.assertTrue(is_link(home / name), name)
            self.assertTrue((home / name).samefile(self.shared["claude"] / name))
        self.assertTrue((home / "projects" / "D--Проект" / "chat.jsonl").is_file())
        self.assertTrue((home / "settings.json").samefile(self.shared["claude"] / "settings.json"))
        own = json.loads((home / ".claude.json").read_text("utf-8"))
        self.assertEqual(own, {"hasCompletedOnboarding": True, "mcpServers": {"docs": {"command": "docs"}}})
        self.assertNotIn("oauthAccount", own, "логин основного аккаунта не копируется")
        if os.name != "nt":
            self.assertEqual(home.stat().st_mode & 0o777, 0o700)
        # A chat written by the second account lands in the shared history.
        (home / "projects" / "D--Проект" / "new.jsonl").write_text("{}", "utf-8")
        self.assertTrue((self.shared["claude"] / "projects" / "D--Проект" / "new.jsonl").is_file())

        remove_managed_directory(home)
        self.assertFalse(home.exists())
        self.assertTrue((self.shared["claude"] / "projects" / "D--Проект" / "chat.jsonl").is_file())
        self.assertTrue((self.shared["claude"] / "projects" / "D--Проект" / "new.jsonl").is_file())
        self.assertEqual((self.shared["claude"] / "settings.json").read_text("utf-8"), '{"model": "opus"}')

    def test_codex_shares_sessions_but_not_auth_or_sqlite(self):
        account = self.store.create("codex", "Codex 2")
        home = account.home
        self.assertTrue(is_link(home / "sessions"))
        self.assertTrue((home / "sessions" / "rollout-1.jsonl").is_file())
        self.assertTrue((home / "config.toml").samefile(self.shared["codex"] / "config.toml"))
        for name in ("auth.json", "state_5.sqlite", "state_5.sqlite-wal"):
            self.assertFalse((home / name).exists(), name)
        remove_managed_directory(home)
        self.assertTrue((self.shared["codex"] / "sessions" / "rollout-1.jsonl").is_file())
        self.assertEqual((self.shared["codex"] / "auth.json").read_text("utf-8"), "private")

    def test_detached_directory_is_merged_back(self):
        account = self.store.create("claude", "A")
        link = account.home / "todos"
        acc._unlink(link)
        link.mkdir()
        (link / "local.json").write_text("[]", "utf-8")
        self.store.repair()
        self.assertTrue(is_link(link))
        self.assertTrue((self.shared["claude"] / "todos" / "local.json").is_file())

    def replace_atomically(self, path: Path, text: str, mtime: float) -> None:
        tmp = path.with_name(path.name + ".new")
        tmp.write_text(text, "utf-8")
        os.utime(tmp, (mtime, mtime))
        os.replace(tmp, path)

    def test_broken_hardlink_newest_file_wins(self):
        account = self.store.create("claude", "A")
        own, shared = account.home / "settings.json", self.shared["claude"] / "settings.json"
        # CLI of the managed account rewrote its settings atomically: the link is broken.
        self.replace_atomically(own, '{"model": "sonnet"}', time.time() + 5)
        self.assertFalse(own.samefile(shared))
        self.store.repair()
        self.assertTrue(own.samefile(shared))
        self.assertEqual(shared.read_text("utf-8"), '{"model": "sonnet"}')
        # Now the main CLI rewrote the shared file: it is newer and wins.
        self.replace_atomically(shared, '{"model": "haiku"}', time.time() + 10)
        self.assertFalse(own.samefile(shared))
        self.store.sync_files("claude")
        self.assertTrue(own.samefile(shared))
        self.assertEqual(own.read_text("utf-8"), '{"model": "haiku"}')

    def test_forget_moves_chats_to_default(self):
        system = system_account("claude")
        self.store.items[system.id] = system
        self.store.defaults["claude"] = system.id
        account = self.store.create("claude", "B")
        self.store.bind("chat", account.id)
        self.store.forget(account)
        self.assertEqual(self.store.sessions["chat"], system.id)
        self.assertEqual(self.store.owner("chat", "claude"), system.id)


class FakeClient:
    connections = []

    def __init__(self, options):
        self.options = options
        self.out = asyncio.Queue()
        FakeClient.connections.append(options)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    async def query(self, text):
        # The real CLI announces the session first; after that the worker resumes it.
        self.out.put_nowait(sdk.SystemMessage(subtype="init", data={"session_id": self.options.session_id or self.options.resume}))
        self.out.put_nowait(sdk.ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1,
                                              is_error=False, num_turns=1, session_id="s"))

    async def receive_messages(self):
        while True:
            yield await self.out.get()

    async def interrupt(self):
        pass


class ChatAccountTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="webapp аккаунт чата ")
        root = Path(self.temp.name)
        self.shared = {"claude": root / "home" / ".claude", "codex": root / "home" / ".codex"}
        cfg = SimpleNamespace(data_dir=root / "data", project_roots=(str(root),), model=None,
                              permission_mode="default", cli_path=None, idle_timeout=30.0)
        cfg.data_dir.mkdir()
        cfg.path_allowed = lambda path: Config.path_allowed(cfg, path)
        self.patches = [patch.dict(acc.SYSTEM_DIR, self.shared),
                        patch("app.accounts.Path.home", return_value=root / "home"),
                        patch("app.runtime.claude.cli_binary", return_value="claude"),
                        patch("app.runner.sessinfo.get_session_info", return_value=None),
                        patch.object(sdk, "ClaudeSDKClient", FakeClient),
                        # иначе ради названия чата запустится настоящий Claude Code
                        patch("app.chat_titles.suggest", AsyncMock(return_value=None))]
        for p in self.patches:
            p.start()
        FakeClient.connections = []
        self.mgr = Manager(cfg)
        self.mgr.accounts.items["c_system"] = system_account("claude")
        self.mgr.accounts.defaults["claude"] = "c_system"
        self.root = root

    async def asyncTearDown(self):
        await self.mgr.shutdown()
        for p in reversed(self.patches):
            p.stop()
        self.temp.cleanup()

    async def until(self, cond, timeout=3):
        async def wait():
            while not cond():
                await asyncio.sleep(0.01)
        await asyncio.wait_for(wait(), timeout)

    async def test_switching_chat_account_reconnects_only_that_chat(self):
        second = self.mgr.accounts.create("claude", "Второй")
        # Without a completed login the account can be neither selected nor made default.
        with self.assertRaises(ValueError):
            self.mgr.set_session_account("chat-a", "claude", second.id)
        with self.assertRaises(ValueError):
            self.mgr.accounts.set_default("claude", second.id)
        self.mgr.accounts.record_status(second, "ok", "second@example.com")
        await self.mgr.send("chat-a", "first", str(self.root))
        await self.mgr.send("chat-b", "other", str(self.root))
        await self.until(lambda: len(FakeClient.connections) == 2)
        self.assertTrue(all("CLAUDE_CONFIG_DIR" not in o.env or not o.env["CLAUDE_CONFIG_DIR"]
                            for o in FakeClient.connections))
        worker = self.mgr.workers["chat-a"]
        await self.until(lambda: not worker.busy)

        result = self.mgr.set_session_account("chat-a", "claude", second.id)
        self.assertEqual(result["accounts"]["claude"], second.id)
        await self.mgr.send("chat-a", "second", str(self.root))
        await self.until(lambda: len(FakeClient.connections) == 3)
        reconnect = FakeClient.connections[-1]
        self.assertEqual(reconnect.env["CLAUDE_CONFIG_DIR"], str(second.home))
        self.assertEqual(reconnect.resume, "chat-a", "история продолжается по тому же sid")
        self.assertEqual(self.mgr.workers["chat-b"].account.id, "c_system", "другой чат не переключается")
        self.assertEqual(self.mgr.accounts.sessions["chat-a"], second.id)
        with self.assertRaises(ValueError):
            self.mgr.set_session_account("chat-a", "codex", second.id)


    async def test_recovery_uses_selected_account_and_original_child(self):
        chat = self.mgr.conversations.create("shared", str(self.root), "claude")
        child = chat.ensure_agent("claude")
        second = self.mgr.accounts.create("claude", "Второй")
        self.mgr.accounts.record_status(second, "ok", None)
        chat.send("saved", [], [], "claude")
        chat.task.cancel()
        await asyncio.gather(chat.task, return_exceptions=True)
        self.mgr.conversations = type(self.mgr.conversations)(self.mgr)
        chat = self.mgr.conversations.get("shared")
        self.mgr.set_session_account("shared", "claude", second.id)
        chat.select("codex")
        self.assertEqual(self.mgr.resume_turns(), ["shared"])
        await asyncio.wait_for(chat.task, 2)
        options = FakeClient.connections[-1]
        self.assertEqual(options.env["CLAUDE_CONFIG_DIR"], str(second.home))
        self.assertEqual(options.session_id or options.resume, child)

    async def test_deleted_account_before_recovery_falls_back_to_default(self):
        chat = self.mgr.conversations.create("shared", str(self.root), "claude")
        child = chat.ensure_agent("claude")
        second = self.mgr.accounts.create("claude", "Удаляемый")
        self.mgr.accounts.record_status(second, "ok", None)
        self.mgr.set_session_account("shared", "claude", second.id)
        chat.send("saved", [], [], "claude")
        chat.task.cancel()
        await asyncio.gather(chat.task, return_exceptions=True)
        self.mgr.conversations = type(self.mgr.conversations)(self.mgr)
        chat = self.mgr.conversations.get("shared")
        with patch("app.runner.cli_run", return_value=SimpleNamespace(returncode=0)):
            await self.mgr.delete_account(second.id)
        self.assertEqual(self.mgr.resume_turns(), ["shared"])
        await asyncio.wait_for(chat.task, 2)
        self.assertEqual(self.mgr.workers[child].account.id, "c_system")

    async def test_account_in_use_cannot_be_deleted(self):
        second = self.mgr.accounts.create("claude", "Второй")
        self.mgr.accounts.record_status(second, "ok", None)
        self.mgr.set_session_account("chat", "claude", second.id)
        worker = SimpleNamespace(account=second, busy=True, queue=asyncio.Queue(), task=None)
        self.mgr.workers["chat"] = worker
        with self.assertRaises(ValueError):
            await self.mgr.delete_account(second.id)
        self.assertIn(second.id, self.mgr.accounts.items)
        del self.mgr.workers["chat"]
        with patch("app.runner.cli_run", return_value=SimpleNamespace(returncode=0, stdout="", stderr="")):
            await self.mgr.delete_account(second.id)
        self.assertNotIn(second.id, self.mgr.accounts.items)
        self.assertFalse(second.home.exists())
        self.assertEqual(self.mgr.accounts.owner("chat", "claude"), "c_system")


class CodexLimitsTests(unittest.IsolatedAsyncioTestCase):
    async def test_limits_are_cached_per_account(self):
        first = Account("x_1", "codex", "A", "managed", dir="a")
        second = Account("x_2", "codex", "B", "managed", dir="b")
        cache = SubscriptionLimits()
        with patch("app.codex._read_subscription_limits",
                   side_effect=lambda account=None: {"account": account.id if account else "system"}) as read:
            results = await asyncio.gather(cache.get(first), cache.get(first), cache.get(second), cache.get())
            self.assertEqual([r["account"] for r in results], ["x_1", "x_1", "x_2", "system"])
            self.assertEqual(read.call_count, 3)
            cache.invalidate("x_1")
            await cache.get(first)
            await cache.get(second)
            self.assertEqual(read.call_count, 4, "сброс кеша одного аккаунта не трогает другие")


if __name__ == "__main__":
    unittest.main()
