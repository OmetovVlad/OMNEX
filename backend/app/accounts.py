"""Локальные аккаунты CLI, общие данные и интерактивный вход."""
from __future__ import annotations

import asyncio
import codecs
import json
import logging
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values

log = logging.getLogger(__name__)
CLI_ENGINES = ("claude", "codex")
ENGINES = (*CLI_ENGINES, "api")  # api — сторонние API-провайдеры (providers.py)
HOME_VAR = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME"}
DEFAULT_DIR = {e: Path.home() / f".{e}" for e in CLI_ENGINES}
CONFIGURED_DIR = {e: Path(value).expanduser().resolve() for e, var in HOME_VAR.items() if (value := os.getenv(var))}
SYSTEM_DIR = {**DEFAULT_DIR, **CONFIGURED_DIR}
AUTH_VARS = {
    "claude": ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY",
               "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY"),
    "codex": ("CODEX_API_KEY", "OPENAI_API_KEY", "CODEX_ACCESS_TOKEN", "CODEX_AUTH_JSON"),
}
DIRECTORIES = {
    "claude": ("projects", "skills", "agents", "commands", "plugins", "output-styles", "file-history", "todos"),
    "codex": ("sessions", "archived_sessions", "skills", "prompts", "agents"),  # agents — роли субагентов
}
FILES = {"claude": {"settings.json": "{}", "CLAUDE.md": ""},
         "codex": {"config.toml": "", "AGENTS.md": ""}}
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_CLI_SID = re.compile(rb'"cliSessionId"\s*:\s*"([\w-]+)"')


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return default


def save_json(path: Path, data) -> None:
    fd, tmp = tempfile.mkstemp(prefix=f".{path.stem}-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def cli_binary(engine: str, configured: str | None = None) -> str:
    # У служб (systemd, launchd, Планировщик) PATH урезан — ищем и в типичных местах установки.
    home = Path.home()
    paths = [home / ".local" / "bin", home / ".claude" / "local", Path("/opt/homebrew/bin"), Path("/usr/local/bin"),
             home / ".npm-global" / "bin", home / ".volta" / "bin", home / ".bun" / "bin"]
    paths += sorted((home / ".nvm" / "versions" / "node").glob("*/bin"), reverse=True,
                    key=lambda p: tuple(int(n) for n in re.findall(r"\d+", p.parent.name)))
    if os.getenv("APPDATA"):
        paths.append(Path(os.environ["APPDATA"]) / "npm")
    found = shutil.which(configured or engine)
    if not found and not configured:
        found = shutil.which(engine, path=os.pathsep.join(map(str, paths)))
        if found and os.name != "nt":
            # npm-обёртки запускаются через «#!/usr/bin/env node»: node лежит рядом, а в PATH службы его нет.
            os.environ["PATH"] = os.pathsep.join([str(Path(found).parent), os.environ.get("PATH", "")])
    if found and os.name == "nt" and Path(found).suffix.lower() in {".cmd", ".bat"} and not configured:
        vendor = Path(found).parent / "node_modules"
        if engine == "codex":
            vendor = vendor / "@openai" / "codex"
            arch = "aarch64" if os.environ.get("PROCESSOR_ARCHITECTURE", "").upper() == "ARM64" else "x86_64"
            binary = next(vendor.glob(f"**/{arch}-pc-windows-msvc/bin/codex.exe"), None)
        else:
            vendor = vendor / "@anthropic-ai"
            binary = next(vendor.glob("claude-code*/**/claude.exe"), None)
        if binary:
            found = str(binary)
    if not found or (os.name == "nt" and engine == "claude" and Path(found).suffix.lower() in {".cmd", ".bat"}):
        raise ValueError(f"{'Claude Code' if engine == 'claude' else 'Codex'} CLI не найден. Установите CLI на сервере WebApp.")
    return found


@dataclass(frozen=True)
class Account:
    id: str
    engine: str
    name: str
    kind: str
    email: str | None = None
    dir: str | None = None
    token: str | None = field(default=None, repr=False)
    desktop: tuple[str, ...] = ()
    created: float = field(default_factory=time.time)
    base_url: str | None = None
    models: tuple = ()
    manual_model_ids: tuple[str, ...] = ()
    only_manual_models: bool = False

    @property
    def home(self) -> Path:
        return Path(self.dir) if self.dir else SYSTEM_DIR[self.engine]

    def env(self) -> dict[str, str]:
        env = {"CLAUDE_CODE_OAUTH_TOKEN": self.token} if self.kind == "token" and self.token else {}
        if self.kind == "managed" or (self.engine in CONFIGURED_DIR and self.home == CONFIGURED_DIR[self.engine]):
            env[HOME_VAR[self.engine]] = str(self.home)
        return env

    def process_env(self) -> dict[str, str]:
        blocked = (*AUTH_VARS[self.engine], HOME_VAR[self.engine], "CLAUDECODE", "ANTHROPIC_BASE_URL")
        return {**{k: v for k, v in os.environ.items() if k.upper() not in blocked and not k.upper().startswith("PROFILE_")},
                **self.env(),
                "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}

    def sdk_env(self) -> dict[str, str]:
        # SDK merges options with the parent environment. Empty values clear inherited overrides.
        blocked = (*AUTH_VARS[self.engine], HOME_VAR[self.engine], "ANTHROPIC_BASE_URL")
        return {**{k: "" for k in os.environ if k.upper() in blocked or k.upper().startswith("PROFILE_")}, **self.env(),
                "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}

    def command(self, *args: str, cli_path: str | None = None) -> list[str]:
        command = [cli_binary(self.engine, cli_path)]
        if self.engine == "codex" and self.kind == "managed":
            command += ["-c", 'cli_auth_credentials_store="file"']
        return command + list(args)


def system_account(engine: str) -> Account:
    return Account("c_system" if engine == "claude" else "x_system", engine,
                   "Claude" if engine == "claude" else "Codex", "system")


def _directory_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _unlink(path: Path) -> None:
    if path.is_junction():
        path.rmdir()
    else:
        path.unlink()


def _link_directory(target: Path, shared: Path) -> None:
    shared.mkdir(parents=True, exist_ok=True)
    if _directory_link(target):
        if target.exists() and target.samefile(shared):
            return
        _unlink(target)
    elif target.exists():
        # Preserve data written locally while the directory was detached.
        for base, dirs, files in os.walk(target):
            relative = Path(base).relative_to(target)
            dest = shared / relative
            dest.mkdir(parents=True, exist_ok=True)
            for name in dirs:
                if _directory_link(Path(base) / name):
                    raise OSError("Обнаружена вложенная ссылка в папке истории")
            for name in files:
                source = Path(base) / name
                out = dest / name
                if out.exists():
                    if source.read_bytes() != out.read_bytes():
                        raise OSError("Обнаружены разные версии общего файла истории")
                else:
                    shutil.copy2(source, out)
        shutil.rmtree(target)
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(shared), str(target))
    else:
        target.symlink_to(shared, target_is_directory=True)


def _copy_file(source: Path, dest: Path) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".shared-", dir=dest.parent)
    os.close(fd)
    try:
        shutil.copy2(source, tmp)
        os.replace(tmp, dest)
    finally:
        Path(tmp).unlink(missing_ok=True)


def _sync_file(shared: Path, targets: list[Path], initial: str) -> None:
    candidates = [p for p in [shared, *targets] if not _directory_link(p) and p.is_file()]
    if candidates:
        newest = max(candidates, key=lambda p: p.stat().st_mtime_ns)
        if newest != shared and (not shared.exists() or not newest.samefile(shared)):
            _copy_file(newest, shared)
    else:
        shared.write_text(initial, "utf-8")
    for target in targets:
        if _directory_link(target):
            _unlink(target)
        if target.exists() and target.samefile(shared):
            continue
        if target.exists() and target.stat().st_mtime_ns == shared.stat().st_mtime_ns:
            # A prior cross-volume copy can already contain the current contents.
            if target.read_bytes() == shared.read_bytes() and target.stat().st_dev != shared.stat().st_dev:
                continue
        temporary = target.with_name(f".shared-{uuid.uuid4().hex}")
        try:
            try:
                os.link(shared, temporary)
            except OSError:
                shutil.copy2(shared, temporary)
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)


def remove_managed_directory(path: Path) -> None:
    if _directory_link(path):
        raise OSError("Папка аккаунта является ссылкой")
    if path.exists():
        for child in path.iterdir():
            if _directory_link(child):
                _unlink(child)
        # Python 3.13 rmtree does not descend into Windows junctions.
        shutil.rmtree(path)


def kill_process(pid: int) -> None:
    """Завершает процесс вместе со всеми потомками (codex-обёртка → node → codex, bash → его команды)."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True,
                       creationflags=NO_WINDOW, timeout=5)
        return
    import psutil

    try:
        parent = psutil.Process(pid)
        family = [*parent.children(recursive=True), parent]
    except psutil.Error:
        return
    for process in family:
        try:
            process.kill()
        except psutil.Error:
            pass
    # Родителя не ждём: его код выхода заберёт владелец Popen/asyncio-процесса.


def cli_run(account: Account, *args: str, cli_path: str | None = None) -> subprocess.CompletedProcess:
    return run_cli_command(account, account.command(*args, cli_path=cli_path), timeout=20)


def run_cli_command(account: Account, command: list[str], *, timeout: float) -> subprocess.CompletedProcess:
    proc = subprocess.Popen(command, env=account.process_env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, creationflags=NO_WINDOW)
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_process(proc.pid)
        if proc.poll() is None:
            proc.kill()
        proc.communicate()
        raise
    return subprocess.CompletedProcess(command, proc.returncode, stdout.decode("utf-8", "replace"),
                                       stderr.decode("utf-8", "replace"))


def _claude_email(path: Path) -> str | None:
    return ((read_json(path, {}) or {}).get("oauthAccount") or {}).get("emailAddress")


def probe(account: Account, cli_path: str | None = None) -> tuple[str, str | None]:
    try:
        if account.engine == "api":
            from .providers import ApiError, fetch_models

            try:
                fetch_models(account.base_url or "", account.token or "")
            except ApiError as exc:
                return ("expired" if exc.status in (401, 403) else "error"), None
            return "ok", None
        if account.kind == "token":
            req = urllib.request.Request("https://api.anthropic.com/api/oauth/profile", headers={
                "Authorization": f"Bearer {account.token}", "anthropic-beta": "oauth-2025-04-20"})
            with urllib.request.urlopen(req, timeout=15) as response:
                return "ok", (json.load(response).get("account") or {}).get("email")
        if account.engine == "claude":
            result = cli_run(account, "auth", "status", "--json", cli_path=cli_path)
            data = json.loads(result.stdout)
            if data.get("loggedIn"):
                cfg = account.home / ".claude.json" if account.kind == "managed" else Path.home() / ".claude.json"
                return "ok", data.get("email") or _claude_email(cfg)
            return ("logged_out" if data.get("loggedIn") is False else "error"), None
        result = cli_run(account, "login", "status")
        if result.returncode == 0:
            from .codex import read_codex_account

            try:
                return "ok", read_codex_account(account).get("email")
            except (OSError, RuntimeError, ValueError):
                return "ok", None
        output = (result.stdout + result.stderr).lower()
        if "not logged in" in output:
            return "logged_out", None
        if "expired" in output:
            return "expired", None
    except urllib.error.HTTPError as exc:
        return ("expired" if exc.code in (401, 403) else "error"), None
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return "error", None


def check_macos_keychain(first: Account, second: Account, cli_path: str | None = None) -> bool:
    """Run after signing into two different managed Claude accounts on macOS."""
    if sys.platform != "darwin" or any(a.engine != "claude" or a.kind != "managed" for a in (first, second)):
        raise ValueError("Нужны два управляемых аккаунта Claude на macOS")
    a, b, a_again = (probe(account, cli_path) for account in (first, second, first))
    return a[0] == b[0] == "ok" and bool(a[1] and b[1]) and a == a_again and a[1] != b[1]


def _public_models(account: Account) -> list[dict]:
    from .providers import model_list

    return [{"value": m["value"], "displayName": m["displayName"], "description": m.get("description") or "",
             "vision": m.get("vision"), "context": m.get("context"), "manual": m.get("manual", False)}
            for m in model_list(account)]


class Accounts:
    def __init__(self, data_dir: Path, env_path: Path | None = None, cli_path: str | None = None):
        self.path = data_dir / "accounts.json"
        self.root = data_dir.resolve() / "accounts"
        self.cli_path = cli_path
        self._lock = threading.RLock()
        self._status_lock = asyncio.Lock()
        self._cache: dict[str, tuple[float, str]] = {}
        self._desktop: dict[str, str] = {}
        self._seen: set[tuple[str, Path]] = set()
        self.deleting: set[str] = set()
        self.jobs: dict[str, LoginJob] = {}
        data = json.loads(self.path.read_text("utf-8")) if self.path.exists() else self._migrate(data_dir, env_path)
        for a in data["accounts"]:
            if a.get("kind") == "api":
                a["engine"] = "api"  # раньше провайдеры хранились как аккаунты Claude
            a["models"] = tuple(a.get("models") or ())
            a["manual_model_ids"] = tuple(a.get("manual_model_ids") or ())
        self.items = {a["id"]: Account(**a) for a in data["accounts"]}
        self.defaults = {engine: data["default"].get(engine) for engine in ENGINES}
        for engine in ENGINES:
            account = self.items.get(self.defaults[engine])
            if self.defaults[engine] and (account is None or account.engine != engine):
                self.defaults[engine] = next((a.id for a in self.items.values() if a.engine == engine), None)
        if not self.defaults["api"]:
            self.defaults["api"] = next((a.id for a in self.items.values() if a.engine == "api"), None)
        self.sessions = data["sessions"]

    def _migrate(self, data_dir: Path, env_path: Path | None) -> dict:
        env = dotenv_values(env_path, encoding="utf-8") if env_path and env_path.is_file() else {}
        legacy = read_json(data_dir / "profiles.json", {}) or {}
        limits_file = data_dir / "limits.json"
        limits = read_json(limits_file, {}) or {}
        conversations = data_dir / "conversations"
        legacy_keys = {match.group(1) for key in env if (match := re.fullmatch(r"PROFILE_(\d+)_(?:NAME|TOKEN|DESKTOP|EMAIL)", key))}
        system = system_account("claude")
        ids = {}
        items = []
        if legacy or legacy_keys or "windows" in limits or any(str(k).isdigit() for k in limits):
            ids["1"] = system.id
        for key in sorted(legacy_keys | ids.keys(), key=int):
            prefix = f"PROFILE_{key}_"
            name, token, desktop, email = [(env.get(prefix + k) or "").strip() for k in ("NAME", "TOKEN", "DESKTOP", "EMAIL")]
            metadata = {"desktop": tuple(p.strip() for p in desktop.split(";") if p.strip()), "email": email or None}
            if key == "1":
                items.append(replace(system, name=name or system.name, **metadata))
            elif token:
                ids[key] = f"c_legacy_{key}"
                items.append(Account(ids[key], "claude", name or f"Профиль {key}", "token", token=token, **metadata))
        default = ids.get(str(legacy.get("active")), ids.get("1"))
        sessions = {sid: ids.get(str(old), default) for sid, old in (legacy.get("sessions") or {}).items() if default}
        if "windows" in limits:
            limits = {system.id: limits}
        else:
            limits = {ids.get(str(old), default) if str(old).isdigit() else old: value for old, value in limits.items()}
        if limits_file.exists() and limits:
            save_json(limits_file, limits)
        for path in conversations.glob("*.json"):
            chat = read_json(path)
            if not isinstance(chat, dict) or "profile" not in chat:
                continue
            old = str(chat["profile"])
            if old.isdigit():
                chat["profile"] = ids.get(old, default or system.id)
            chat.setdefault("accounts", {}).setdefault("claude", chat["profile"])
            save_json(path, chat)
        data = {"accounts": [asdict(a) for a in items], "default": {"claude": default, "codex": None}, "sessions": sessions}
        save_json(self.path, data)
        return data

    def _save(self) -> None:
        save_json(self.path, {"accounts": [asdict(a) for a in self.items.values()],
                              "default": self.defaults, "sessions": self.sessions})

    def require(self, account_id: str, engine: str | None = None) -> Account:
        account = self.items.get(account_id)
        if account is None or (engine and engine != account.engine):
            raise ValueError("Аккаунт не найден")
        if account_id in self.deleting:
            raise ValueError("Аккаунт удаляется")
        return account

    def normalize(self, engine: str, account_id: str | None) -> str | None:
        account = self.items.get(account_id)
        return account.id if account and account.engine == engine else self.defaults[engine]

    def for_engine(self, engine: str, account_id: str | None = None) -> Account:
        selected = self.normalize(engine, account_id)
        if selected:
            return self.require(selected, engine)
        if engine == "api":
            raise ValueError("Сначала добавьте API-провайдер в разделе «API-провайдеры»")
        return system_account(engine)

    def status(self, account: Account) -> str:
        return self._cache.get(account.id, (0, "logged_out" if account.kind == "managed" else "ok"))[1]

    def require_ready(self, account_id: str, engine: str) -> Account:
        """Only an account with a completed login can serve chats."""
        account = self.require(account_id, engine)
        job = self.jobs.get(account_id)
        if (job and job.active) or self.status(account) != "ok":
            raise ValueError(f"Сначала войдите в аккаунт «{account.name}»")
        return account

    def set_default(self, engine: str, account_id: str) -> None:
        self.require_ready(account_id, engine)
        self.defaults[engine] = account_id
        self._save()

    def bind(self, sid: str, account_id: str | None) -> None:
        if self.sessions.get(sid) != account_id:
            if account_id:
                self.sessions[sid] = account_id
            else:
                self.sessions.pop(sid, None)
            self._save()

    def _scan_desktop(self) -> None:
        with self._lock:
            for account in list(self.items.values()):
                for root in account.desktop:
                    for path in (Path(root).expanduser() / "claude-code-sessions").glob("*/*/local_*.json"):
                        key = (account.id, path)
                        if key in self._seen:
                            continue
                        try:
                            with path.open("rb") as stream:
                                match = _CLI_SID.search(stream.read(2048))
                        except OSError:
                            continue
                        self._seen.add(key)
                        if match:
                            self._desktop[match.group(1).decode("ascii")] = account.id

    def owner(self, sid: str, engine: str) -> str | None:
        account_id = self.sessions.get(sid)
        if engine == "claude":
            account_id = account_id or self._desktop.get(sid)
        if not account_id and engine in CLI_ENGINES:
            account_id = system_account(engine).id
        return self.normalize(engine, account_id)

    def prepare(self, account: Account) -> None:
        if account.engine == "api":
            return  # провайдеру не нужны папки CLI
        if account.kind != "managed":
            self.sync_files(account.engine)
            return
        with self._lock:
            if account.home != self.root / account.id or _directory_link(account.home) or _directory_link(self.root):
                raise OSError("Некорректная папка аккаунта")
            account.home.mkdir(mode=0o700, parents=True, exist_ok=True)
            if os.name != "nt":
                account.home.chmod(0o700)
            for name in DIRECTORIES[account.engine]:
                _link_directory(account.home / name, SYSTEM_DIR[account.engine] / name)
            config = account.home / ".claude.json"
            if account.engine == "claude" and not config.exists():
                common = read_json(Path.home() / ".claude.json", {}) or {}
                save_json(config, {"hasCompletedOnboarding": True, "mcpServers": common.get("mcpServers") or {}})
            self.sync_files(account.engine, extra=account)

    def sync_files(self, engine: str, extra: Account | None = None) -> None:
        with self._lock:
            shared = SYSTEM_DIR[engine]
            accounts = {a.id: a for a in list(self.items.values()) if a.engine == engine and a.kind == "managed"
                        and a.id not in self.deleting and a.home.is_dir() and not _directory_link(a.home)}
            if extra:
                accounts[extra.id] = extra
            if accounts:
                for name, initial in FILES[engine].items():
                    _sync_file(shared / name, [a.home / name for a in accounts.values()], initial)

    def repair(self) -> None:
        for account in list(self.items.values()):
            try:
                self.prepare(account)
            except OSError:
                log.warning("Не удалось восстановить связи CLI аккаунта %s", account.id)
        self._scan_desktop()

    def create(self, engine: str, name: str) -> Account:
        name = self.valid_name(name)
        account_id = ("c_" if engine == "claude" else "x_") + uuid.uuid4().hex
        account = Account(account_id, engine, name, "managed", dir=str(self.root / account_id))
        try:
            self.prepare(account)
            self.items[account_id] = account
            self._save()
        except OSError:
            self.items.pop(account_id, None)
            remove_managed_directory(account.home)
            raise
        self._cache[account.id] = (time.monotonic(), "logged_out")
        return account

    @staticmethod
    def _provider_models(base_url: str, token: str) -> list[dict]:
        from .providers import ApiError, fetch_models

        try:
            models = fetch_models(base_url, token)
        except ApiError as exc:
            if exc.status in (401, 403):
                raise ValueError(f"Провайдер отклонил ключ (HTTP {exc.status})") from None
            raise ValueError(f"Провайдер вернул ошибку: {exc.message} (HTTP {exc.status})") from None
        except (OSError, ValueError):
            raise ValueError("Не удалось связаться с провайдером. Проверьте адрес API") from None
        if not models:
            raise ValueError("Провайдер не вернул ни одной модели")
        return models

    async def create_api(self, name: str, base_url: str, token: str) -> Account:
        from .providers import normalize_url

        name, base_url, token = self.valid_name(name), normalize_url(base_url), token.strip()
        if not token:
            raise ValueError("Введите API-ключ")
        models = await asyncio.to_thread(self._provider_models, base_url, token)
        account = Account("a_" + uuid.uuid4().hex, "api", name, "api", token=token, base_url=base_url,
                          models=tuple(models))
        self.items[account.id] = account
        self.defaults["api"] = self.defaults["api"] or account.id
        self._save()
        self._cache[account.id] = (time.monotonic(), "ok")
        return account

    async def refresh_api(self, account_id: str) -> Account:
        account = self.require(account_id, "api")
        models = await asyncio.to_thread(self._provider_models, account.base_url or "", account.token or "")
        account = self.items[account_id] = replace(self.require(account_id, "api"), models=tuple(models))
        self._save()
        self._cache[account.id] = (time.monotonic(), "ok")
        return account

    def set_api_model(self, account_id: str, model_id: str, enabled: bool) -> None:
        account = self.require(account_id, "api")
        model_id = model_id.strip()
        if (not 0 < len(model_id) <= 256 or model_id == "default" or not model_id.isprintable()
                or any(char.isspace() for char in model_id)):
            raise ValueError("Введите ID модели без пробелов (до 256 символов)")

        ids = account.manual_model_ids
        if enabled == (model_id in ids):
            return
        ids = (*ids, model_id) if enabled else tuple(value for value in ids if value != model_id)
        self.items[account_id] = replace(account, manual_model_ids=ids)
        try:
            self._save()
        except OSError:
            self.items[account_id] = account
            raise

    def set_api_manual_only(self, account_id: str, enabled: bool) -> None:
        account = self.require(account_id, "api")
        self.items[account_id] = replace(account, only_manual_models=bool(enabled))
        try:
            self._save()
        except OSError:
            self.items[account_id] = account
            raise

    @staticmethod
    def valid_name(name: str) -> str:
        if not 0 < len(name.strip()) <= 120:
            raise ValueError("Введите название аккаунта длиной до 120 символов")
        return name.strip()

    def rename(self, account_id: str, name: str) -> None:
        self.items[account_id] = replace(self.require(account_id), name=self.valid_name(name))
        self._save()

    def forget(self, account: Account, session_ids=()) -> None:
        del self.items[account.id]
        if self.defaults[account.engine] == account.id:
            remaining = [a for a in self.items.values() if a.engine == account.engine and a.id not in self.deleting]
            self.defaults[account.engine] = next((a.id for a in remaining if self._cache.get(a.id, (0, ""))[1] == "ok"),
                                                 remaining[0].id if remaining else None)
        default = self.defaults[account.engine]
        self.sessions = {sid: default if aid == account.id else aid for sid, aid in self.sessions.items()
                         if aid != account.id or default}
        if default:
            self.sessions.update({sid: default for sid in session_ids})
        self._desktop = {sid: default if aid == account.id else aid for sid, aid in self._desktop.items()
                         if aid != account.id or default}
        self._cache.pop(account.id, None)
        self.jobs.pop(account.id, None)
        self._save()

    async def discover(self) -> None:
        candidates = [system_account(e) for e in CLI_ENGINES if system_account(e).id not in self.items]
        results = await asyncio.gather(*(asyncio.to_thread(probe, a, self.cli_path if a.engine == "claude" else None)
                                         for a in candidates))
        for account, (status, email) in zip(candidates, results):
            if status == "ok" and account.id not in self.items:
                self.items[account.id] = replace(account, email=email)
                self.defaults[account.engine] = self.defaults[account.engine] or account.id
                self._cache[account.id] = (time.monotonic(), status)
                self._save()

    async def statuses(self) -> None:
        async with self._status_lock:
            now = time.monotonic()
            pending = [a for a in self.items.values() if a.id not in self.deleting
                       and not (a.id in self.jobs and self.jobs[a.id].active)
                       and now - self._cache.get(a.id, (float("-inf"), ""))[0] >= 60]
            results = await asyncio.gather(*(asyncio.to_thread(probe, a, self.cli_path if a.engine == "claude" else None)
                                             for a in pending))
            for account, (status, email) in zip(pending, results):
                if account.id in self.items and self._cache.get(account.id, (0, ""))[0] <= now:
                    self.record_status(self.items[account.id], status, email)

    def record_status(self, account: Account, status: str, email: str | None) -> None:
        self._cache[account.id] = (time.monotonic(), status)
        if (email and account.email != email) or (status == "ok" and not self.defaults[account.engine]):
            self.items[account.id] = replace(account, email=email or account.email)
            if status == "ok":
                self.defaults[account.engine] = self.defaults[account.engine] or account.id
            self._save()

    def public(self) -> dict:
        return {"defaultAccount": dict(self.defaults), "accounts": [
            {"id": a.id, "engine": a.engine, "name": a.name, "email": a.email, "kind": a.kind,
             "isDefault": a.id == self.defaults[a.engine],
             "status": self._cache.get(a.id, (0, "logged_out" if a.kind == "managed" else "error"))[1],
             **({"base_url": a.base_url, "models": _public_models(a), "only_manual_models": a.only_manual_models} if a.engine == "api" else {})}
            for a in self.items.values()]}

    def local_login_available(self) -> bool:
        return not any(job.local and job.active for job in self.jobs.values())

    def login(self, account: Account, local: bool, publish, changed) -> LoginJob:
        current = self.jobs.get(account.id)
        if current and current.active:
            raise ValueError("Вход для этого аккаунта уже выполняется")
        if account.kind == "token":
            raise ValueError("Войдите через новый аккаунт Claude, чтобы заменить старый токен")
        if account.engine == "api":
            raise ValueError("API-провайдеру вход не нужен — удалите его и добавьте с новым ключом")
        local = account.engine == "codex" and local
        if local and not self.local_login_available():
            raise ValueError("Уже выполняется вход Codex через браузер. Завершите или отмените его.")
        job = LoginJob(self, account, local, publish, changed)
        self.jobs[account.id] = job
        job.task = asyncio.create_task(job.run(), name=f"login:{account.id}")
        return job

    async def shutdown(self) -> None:
        await asyncio.gather(*(job.cancel() for job in self.jobs.values() if job.active))


_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_URL = re.compile(r"https://[^\s<>\x1b]+(?=\s|[<>\x1b])")
_DEVICE = re.compile(r"\b[A-Z0-9]{4,6}-[A-Z0-9]{4,6}\b")
_CODE_PROMPT = re.compile(r"(?:paste|enter|input)[^\r\n]{0,100}(?:code|authorization code)", re.I)


class LoginJob:
    def __init__(self, store: Accounts, account: Account, local: bool, publish, changed):
        self.store, self.account, self.local = store, account, local
        self.publish, self.changed = publish, changed
        self.task: asyncio.Task | None = None
        self.proc: asyncio.subprocess.Process | None = None
        self.state = "starting"
        self.url: str | None = None
        self.code: str | None = None
        self.needs_code = False
        self.message: str | None = None
        self.attempt = time.time_ns() // 1000
        self.revision = 0

    @property
    def active(self) -> bool:
        return self.task is not None and not self.task.done()

    def public(self) -> dict:
        return {"id": self.account.id, "state": self.state, "url": self.url, "code": self.code,
                "needsCode": self.needs_code, "message": self.message,
                "attempt": self.attempt, "revision": self.revision}

    def emit(self) -> None:
        self.revision += 1
        self.publish({"type": "account_login", **self.public()})

    def _output(self, chunk: str) -> None:
        clean = _ANSI.sub("", chunk)
        url = self.url
        for match in _URL.finditer(clean):
            candidate = match.group().rstrip(").,")
            try:
                host = urlsplit(candidate).hostname
            except ValueError:
                continue
            if self.account.engine == "claude":
                allowed = bool(host and any(host == d or host.endswith("." + d)
                                            for d in ("claude.ai", "claude.com", "anthropic.com")))
            else:
                allowed = host == "auth.openai.com"
            if allowed:
                url = candidate
                break
        code = self.code
        needs_code = self.needs_code
        if self.account.engine == "codex" and not self.local:
            match = _DEVICE.search(clean)
            if match:
                code = match.group()
        if self.account.engine == "claude" and _CODE_PROMPT.search(clean):
            needs_code = True
        if (url, code, needs_code) != (self.url, self.code, self.needs_code):
            self.url, self.code, self.needs_code = url, code, needs_code
            self.state = "waiting_user"
            self.emit()

    async def _start(self) -> None:
        account = self.account
        await asyncio.to_thread(self.store.prepare, account)
        if account.engine == "claude":
            args = ["auth", "login"]
            if account.email:
                args += ["--email", account.email]
            command = account.command(*args, cli_path=self.store.cli_path)
        else:
            command = account.command("login", *([] if self.local else ["--device-auth"]))
        start = asyncio.create_task(asyncio.create_subprocess_exec(
            *command, env=account.process_env(), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT, creationflags=NO_WINDOW))
        try:
            self.proc = await asyncio.shield(start)
        except asyncio.CancelledError:
            self.proc = await start
            raise
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        output = ""
        while chunk := await self.proc.stdout.read(4096):
            output = (output + decoder.decode(chunk))[-16384:]
            self._output(output)
        self._output(output + decoder.decode(b"", final=True) + "\n")
        if await self.proc.wait() != 0:
            if self.local and ("1455" in output or "already in use" in output):
                raise ValueError("Порт 1455 занят. Завершите другой вход Codex и повторите попытку.")
            if account.engine == "codex" and not self.local and ("403" in output or "device" in output.lower()):
                raise ValueError("Не удалось войти по коду. Проверьте, разрешён ли вход по коду устройства в настройках ChatGPT.")
            raise ValueError("CLI не завершил вход. Повторите попытку.")

    async def run(self) -> None:
        self.emit()
        try:
            async with asyncio.timeout(600):
                await self._start()
                status, email = await asyncio.to_thread(
                    probe, self.account, self.store.cli_path if self.account.engine == "claude" else None)
            if status != "ok":
                raise ValueError("CLI не подтвердил вход в аккаунт.")
            self.store.record_status(self.store.require(self.account.id), status, email)
            self.state, self.message = "success", "Вход выполнен"
        except asyncio.CancelledError:
            self.state, self.message = "error", "Вход отменён"
        except TimeoutError:
            self.state, self.message = "error", "Время ожидания входа истекло"
        except ValueError as exc:
            self.state, self.message = "error", str(exc)
        except (OSError, subprocess.SubprocessError):
            self.state, self.message = "error", "Не удалось запустить CLI или подготовить папку аккаунта"
        finally:
            try:
                if self.proc and self.proc.returncode is None:
                    await asyncio.to_thread(kill_process, self.proc.pid)
                    if self.proc.returncode is None:
                        try:
                            self.proc.kill()
                        except ProcessLookupError:
                            pass
                    await self.proc.communicate()
            finally:
                self.url, self.code, self.needs_code = None, None, False
                self.emit()
                self.changed(self.account)

    async def submit(self, code: str) -> None:
        if not (self.active and self.needs_code and self.proc and self.proc.stdin and self.proc.returncode is None):
            raise ValueError("CLI сейчас не ожидает код")
        code = code.strip()
        if not code or len(code) > 2048 or "\n" in code or "\r" in code:
            raise ValueError("Введите код из окна входа")
        try:
            self.proc.stdin.write((code + "\n").encode("utf-8"))
            await self.proc.stdin.drain()
        except (BrokenPipeError, ConnectionResetError):
            raise ValueError("CLI завершил вход") from None

    async def cancel(self) -> None:
        if self.active:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            if self.state == "starting":
                self.state, self.message = "error", "Вход отменён"
                self.emit()
