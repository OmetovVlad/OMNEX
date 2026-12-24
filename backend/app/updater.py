"""Обновление OMNEX из GitHub: проверка новых коммитов в main и установка в один клик из интерфейса.

Проверка: у установки через git — `git fetch` (работает и с форками, без лимитов GitHub API),
у установки из ZIP (без .git) — GitHub API. Применение:
  1) проверки: нет локальных правок и непубликованных коммитов, агенты не работают;
  2) fast-forward до main (ZIP-установка при этом превращается в git-клон);
  3) npm ci, если изменились зависимости интерфейса; сборка в dist-next и подмена dist;
  4) если изменился бэкенд — перезапуск. Python-зависимости ставятся при следующем старте
     (app/__main__.py) — на Windows pip не может заменить уже загруженные модули.
Ошибка на шагах 3–4 откатывает код на прежний коммит; старая сборка интерфейса остаётся на месте.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    from .cli_updates import CliUpdates

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
PENDING = BACKEND / ".update-pending.json"  # что доделать при следующем старте (pip)
DEFAULT_REMOTE = "https://github.com/OmetovVlad/OMNEX.git"
CHECK_EVERY = 3600
CHECK_ON_OPEN = 15 * 60  # при открытии интерфейса проверяем, если прошлая проверка старше
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# Куда скачивается проверяемая версия. Своя ссылка вместо FETCH_HEAD: FETCH_HEAD git переписывает
# поверх старого файла, а в папках iCloud Drive/Dropbox/OneDrive такой файл может быть выгружен облаком,
# и macOS отвечает «Resource deadlock avoided». Ссылки git пишет через новые файлы — им это не мешает.
FETCH_REF = "refs/omnex/update"
# Ошибки файловой системы облачных и сетевых папок: часто проходят при повторе, пока облако возвращает файл.
CLOUD_ERRORS = ("Resource deadlock avoided", "Operation timed out", "Stale file handle")


class UpdateError(RuntimeError):
    pass


def explain(exc: Exception) -> str:
    """Текст ошибки для интерфейса: системные ошибки облачных папок — с подсказкой, что делать."""
    text = str(exc)
    if any(sign in text for sign in CLOUD_ERRORS):
        return ("система не дала git записать файлы в папку OMNEX. Так бывает, если папка лежит "
                "в iCloud Drive (например, в «Документах» или на «Рабочем столе» на Mac), Dropbox, OneDrive "
                "или на сетевом диске. Перенесите OMNEX в обычную папку, например ~/OMNEX. "
                f"Ответ git: {text}")
    return text


def _env_flag(name: str, default: bool) -> bool:
    value = (os.getenv(name) or "").strip().lower()
    return default if not value else value in ("1", "true", "yes", "on")


def github_slug(url: str) -> str | None:
    found = re.search(r"github\.com[:/]+([\w.-]+/[\w.-]+?)(?:\.git)?/?$", url.strip())
    return found[1] if found else None


def build_id(dist: Path | None = None) -> str | None:
    """Идентификатор сборки интерфейса: его же знает и сам фронт (__BUILD_ID__), так он понимает, что устарел."""
    try:
        return json.loads(((dist or FRONTEND / "dist") / "build.json").read_text("utf-8")).get("build")
    except (OSError, ValueError):
        return None


class Updater:
    def __init__(self, publish: Callable[[dict], None], busy: Callable[[], bool], root: Path = ROOT,
                 *, cli: CliUpdates | None = None):
        self.publish, self.busy, self.root = publish, busy, root
        self.cli = cli
        self.cli_target: str | None = None
        self.frontend = root / "frontend"
        self.pending = root / "backend" / PENDING.name
        self.branch = (os.getenv("UPDATE_BRANCH") or "main").strip()
        self.enabled = _env_flag("UPDATE_CHECK", True)
        self.state = "idle"  # idle | checking | updating | restarting | error
        self.step: str | None = None
        self.error: str | None = None
        self.log_tail = ""
        self.latest: dict | None = None
        self.checked: float | None = None
        self._task: asyncio.Task | None = None
        self._open_check: asyncio.Task | None = None
        self._current: dict | None = None  # git-вызовы не на каждый статус: он уходит при каждом подключении
        self._slug: str | None = None
        self._lock = asyncio.Lock()

    # --- git ---

    def git(self, *args: str, timeout: float = 120, check: bool = True) -> str:
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
        result = subprocess.run(["git", *args], cwd=self.root, capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=timeout, env=env, creationflags=NO_WINDOW,
                                stdin=subprocess.DEVNULL)
        if check and result.returncode != 0:
            raise UpdateError((result.stderr or result.stdout).strip()[-800:] or f"git {args[0]}: код {result.returncode}")
        return result.stdout.strip()

    def is_git(self) -> bool:
        return (self.root / ".git").exists() and shutil.which("git") is not None

    def remote_url(self) -> str:
        configured = (os.getenv("UPDATE_REMOTE") or "").strip()
        if configured:
            return configured
        if self.is_git():
            url = self.git("remote", "get-url", "origin", check=False)
            if url:
                return url
        return DEFAULT_REMOTE

    def current(self) -> dict:
        if self._current is None:
            self._current = self._read_current()
        return self._current

    def repo(self) -> str | None:
        if self._slug is None:
            self._slug = github_slug(self.remote_url()) or ""
        return self._slug or None

    def _read_current(self) -> dict:
        if not self.is_git():
            return {"sha": None, "short": None, "date": None, "branch": None, "git": False}
        sha = self.git("rev-parse", "HEAD", check=False)
        return {"sha": sha or None, "short": sha[:7] if sha else None,
                "date": self.git("log", "-1", "--format=%cI", check=False) or None,
                "branch": self.git("rev-parse", "--abbrev-ref", "HEAD", check=False) or None, "git": True}

    def _fetch(self) -> str:
        configured = (os.getenv("UPDATE_REMOTE") or "").strip()
        origin = self.git("remote", "get-url", "origin", check=False)
        source = "origin" if origin and configured in ("", origin) else configured or DEFAULT_REMOTE
        for attempt in range(3):
            try:
                return self._fetch_once(source)
            except UpdateError as exc:
                if attempt == 2 or not any(sign in str(exc) for sign in CLOUD_ERRORS):
                    raise
                time.sleep(2 + attempt * 3)
        raise AssertionError("unreachable")

    def _fetch_once(self, source: str) -> str:
        try:
            self.git("fetch", "--quiet", "--no-write-fetch-head", source,
                     f"+refs/heads/{self.branch}:{FETCH_REF}", timeout=180)
            return self.git("rev-parse", FETCH_REF)
        except UpdateError as exc:
            if "no-write-fetch-head" not in str(exc):  # git старше 2.29 не знает флаг — прежний способ
                raise
        self.git("fetch", "--quiet", source, self.branch, timeout=180)
        return self.git("rev-parse", "FETCH_HEAD")

    @staticmethod
    def _commits(raw: str) -> list[dict]:
        out = []
        for line in raw.splitlines():
            parts = line.split("\x1f")
            if len(parts) == 4:
                out.append({"sha": parts[0], "title": parts[1], "author": parts[2], "date": parts[3]})
        return out

    # --- проверка ---

    def _check_sync(self) -> dict:
        if self.is_git():
            branch = self.git("rev-parse", "--abbrev-ref", "HEAD", check=False)
            if branch != self.branch:  # разработка в своей ветке — обновлять нечего
                return {"sha": None, "short": None, "behind": 0, "ahead": 0, "commits": [], "zip": False, "branch": branch}
            head = self._fetch()
            behind = int(self.git("rev-list", "--count", f"HEAD..{head}") or 0)
            ahead = int(self.git("rev-list", "--count", f"{head}..HEAD") or 0)
            commits = self._commits(self.git("log", "-n", "30", "--format=%h%x1f%s%x1f%an%x1f%cI", f"HEAD..{head}"))
            return {"sha": head, "short": head[:7], "behind": behind, "ahead": ahead, "commits": commits, "zip": False}
        slug = github_slug(self.remote_url())
        if not slug:  # не GitHub: узнаём только последний коммит, без списка изменений
            found = self.git("ls-remote", self.remote_url(), f"refs/heads/{self.branch}", timeout=60).split()
            head = found[0] if found else None
            return {"sha": head, "short": head[:7] if head else None, "behind": None, "ahead": 0, "commits": [], "zip": True}
        request = urllib.request.Request(f"https://api.github.com/repos/{slug}/commits?sha={self.branch}&per_page=10",
                                         headers={"Accept": "application/vnd.github+json", "User-Agent": "omnex-updater"})
        with urllib.request.urlopen(request, timeout=20) as response:
            data = json.load(response)
        commits = [{"sha": c["sha"][:7], "title": (c["commit"]["message"] or "").splitlines()[0],
                    "author": c["commit"]["author"]["name"], "date": c["commit"]["committer"]["date"]} for c in data]
        head = data[0]["sha"] if data else None
        # Версию ZIP-архива узнать нельзя: предлагаем обновиться до последней.
        return {"sha": head, "short": head[:7] if head else None, "behind": None, "ahead": 0, "commits": commits, "zip": True}

    async def _check_omnex(self) -> None:
        try:
            self.latest = await asyncio.to_thread(self._check_sync)
        except Exception as exc:
            log.warning("Проверка обновлений OMNEX: %s", exc)
            self.latest = None
            self.error = f"Не удалось проверить обновления OMNEX. {explain(exc)}"

    async def check(self, force: bool = False) -> dict:
        if (not self.enabled and not force) or self.state == "checking":
            return self.public()
        async with self._lock:
            if self.updating:
                return self.public()
            if not force and self.checked and time.time() - self.checked < 60:
                return self.public()
            self.state, self.error = "checking", None
            self.emit()
            try:
                if self.cli:
                    await asyncio.gather(self._check_omnex(), self.cli.check())
                else:
                    await self._check_omnex()
                self.checked = time.time()
            finally:
                self.state = "idle"
                self.emit()
            return self.public()

    async def loop(self) -> None:
        await asyncio.sleep(30)  # не мешаем старту
        while True:
            await self.check()
            await asyncio.sleep(CHECK_EVERY)

    def check_on_open(self) -> None:
        """Кто-то открыл интерфейс: если давно не проверяли — проверить в фоне (git fetch дешёвый)."""
        if self.enabled and self.state == "idle" and (not self.checked or time.time() - self.checked > CHECK_ON_OPEN):
            if not (self._open_check and not self._open_check.done()):
                self._open_check = asyncio.create_task(self.check())

    def available(self) -> bool:
        latest = self.latest or {}
        return bool(latest.get("zip") and latest.get("sha")) or bool(latest.get("behind"))

    def public(self) -> dict:
        return {"type": "update", "state": "updating" if self.cli_target else self.state,
                "target": self.cli_target or "omnex", "cli": dict(self.cli.status) if self.cli else {},
                "step": self.step, "error": self.error, "log": self.log_tail,
                "current": self.current(), "latest": self.latest, "available": self.available(),
                "checked": self.checked, "enabled": self.enabled, "build": build_id(self.frontend / "dist"),
                "repo": self.repo()}

    def emit(self) -> None:
        try:
            self.publish(self.public())
        except Exception:
            log.exception("Не удалось отправить статус обновления")

    # --- применение ---

    @property
    def updating(self) -> bool:
        return self.cli_target is not None or self.state in ("updating", "restarting")

    async def apply(self, target: str = "omnex") -> None:
        async with self._lock:
            if self.updating:
                raise UpdateError("Обновление уже идёт")
            if self.busy():
                raise UpdateError("Сейчас работают агенты. Дождитесь окончания ответов и обновите.")
            if target != "omnex":
                if not self.cli or not self.cli.status.get(target, {}).get("available"):
                    raise UpdateError("Нет доступного обновления CLI. Проверьте версии ещё раз.")
                self.cli_target = target
                self.emit()
                self._task = asyncio.create_task(self._run_cli(target))
                return
            self.state, self.error, self.log_tail, self.step = "updating", None, "", "Подготовка"
            self.emit()
            self._task = asyncio.create_task(self._run())

    async def _run_cli(self, engine: str) -> None:
        try:
            await self.cli.install(engine)
        finally:
            self.cli_target = None
            self.emit()

    def _set_step(self, text: str) -> None:
        self.step = text
        log.info("Обновление: %s", text)
        loop = self._loop
        loop.call_soon_threadsafe(self.emit)

    async def _run(self) -> None:
        self._loop = asyncio.get_running_loop()
        try:
            restart = await asyncio.to_thread(self._apply_sync)
        except Exception as exc:
            self._current = None
            log.exception("Обновление не удалось")
            self.state, self.step, self.error = "error", None, explain(exc)
            self.emit()
            return
        self.latest = {**(self.latest or {}), "behind": 0, "commits": [], "zip": False}
        self.checked = time.time()
        if restart:
            # В статусе остаётся версия работающего процесса, пока новый сервер не примет подключение.
            self.state, self.step = "restarting", "Перезапуск сервера"
            self.emit()
            await asyncio.sleep(1.5)  # статус успевает уйти в браузеры
            restart_process()
        else:
            self._current = self._slug = None
            self.state, self.step = "idle", None
            self.emit()

    def _run_tool(self, command: list[str], cwd: Path, timeout: float = 900) -> None:
        result = subprocess.run(command, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                timeout=timeout, creationflags=NO_WINDOW, stdin=subprocess.DEVNULL)
        self.log_tail = (result.stdout + result.stderr)[-3000:]
        if result.returncode != 0:
            raise UpdateError(f"{Path(command[0]).stem} {command[1]} завершился с кодом {result.returncode}")

    def _apply_sync(self) -> bool:
        """Возвращает True, если нужен перезапуск бэкенда."""
        self._set_step("Скачиваю обновление")
        if self.is_git():
            branch = self.git("rev-parse", "--abbrev-ref", "HEAD")
            if branch != self.branch:
                raise UpdateError(f"Обновляется только ветка {self.branch}, сейчас открыта {branch}")
            dirty = self.git("diff", "HEAD", "--name-only")
            if dirty:
                files = ", ".join(dirty.splitlines()[:5])
                raise UpdateError(f"В папке OMNEX есть изменённые файлы ({files}). Сохраните их или отмените и повторите.")
            old = self.git("rev-parse", "HEAD")
            head = self._fetch()
            if self.git("rev-list", "--count", f"{head}..HEAD") != "0":
                raise UpdateError("В этой копии есть коммиты, которых нет на GitHub. Обновление вручную: git pull")
            if old == head:
                return False
            self.git("merge", "--ff-only", "--quiet", head)
            changed = self.git("diff", "--name-only", old, head).splitlines()
        else:
            # Установка из ZIP: превращаем папку в git-клон. Настройки, данные и окружения не отслеживаются git и сохраняются.
            old = None
            self.git("init", "--quiet")
            self.git("remote", "add", "origin", self.remote_url(), check=False)
            head = self._fetch()
            self.git("reset", "--hard", "--quiet", head)
            self.git("branch", "-M", self.branch, check=False)
            self.git("branch", "--set-upstream-to", f"origin/{self.branch}", check=False)
            changed = ["backend/", "backend/requirements.txt", "frontend/"]
        try:
            backend_changed = any(path.startswith("backend/") for path in changed)
            if "backend/requirements.txt" in changed:
                self.pending.write_text(json.dumps({"pip": True, "from": old, "to": head}), "utf-8")
            had_front = (self.frontend / "dist" / "index.html").exists()
            if not had_front or any(path.startswith("frontend/") for path in changed):
                self._build_frontend(changed)
                backend_changed = backend_changed or not had_front  # раздачу статики монтирует только старт
        except Exception:
            if old:
                self.git("reset", "--hard", "--quiet", old, check=False)
            self.pending.unlink(missing_ok=True)
            raise
        return backend_changed

    def _build_frontend(self, changed: list[str]) -> None:
        npm = shutil.which("npm.cmd" if os.name == "nt" else "npm") or shutil.which("npm")
        if not npm:
            raise UpdateError("npm не найден — интерфейс собрать нельзя")
        deps = {"frontend/package.json", "frontend/package-lock.json"}
        if deps & set(changed) or not (self.frontend / "node_modules").exists():
            self._set_step("Устанавливаю зависимости интерфейса")
            self._run_tool([npm, "ci", "--no-audit", "--no-fund", "--loglevel=error"], self.frontend)
        self._set_step("Собираю интерфейс")
        staging, dist, old = self.frontend / "dist-next", self.frontend / "dist", self.frontend / "dist-old"
        shutil.rmtree(staging, ignore_errors=True)
        self._run_tool([npm, "run", "build", "--", "--outDir", "dist-next", "--emptyOutDir"], self.frontend)
        if not (staging / "index.html").exists():
            raise UpdateError("Сборка интерфейса не создала index.html")
        self._set_step("Подменяю интерфейс")
        shutil.rmtree(old, ignore_errors=True)
        for attempt in range(10):  # на Windows файл может быть открыт на миг текущим запросом
            try:
                if dist.exists():
                    dist.rename(old)
                staging.rename(dist)
                break
            except OSError:
                if old.exists() and not dist.exists():
                    old.rename(dist)
                if attempt == 9:
                    raise
                time.sleep(0.5)
        shutil.rmtree(old, ignore_errors=True)


# Окружение процесса до чтения .env (app/__main__.py): новый процесс получает его и сам перечитывает .env.
# Переменные, заданные при запуске (например, PORT), сохраняются.
BOOT_ENV: dict[str, str] | None = None


def clean_env() -> dict[str, str]:
    if BOOT_ENV is not None:
        return dict(BOOT_ENV)
    from dotenv import dotenv_values

    keys = set(dotenv_values(BACKEND / ".env")) if (BACKEND / ".env").exists() else set()
    return {k: v for k, v in os.environ.items() if k not in keys}


def restart_process() -> None:
    """Перезапуск бэкенда после обновления. Под супервизором достаточно выйти — он поднимет новый процесс."""
    logging.shutdown()
    if os.getenv("OMNEX_SUPERVISED"):
        os._exit(0)
    env = clean_env()
    args = [sys.executable, "-m", "app"]
    if os.name == "nt":
        env["OMNEX_RESTART_AFTER_PID"] = str(os.getpid())
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        subprocess.Popen(args, cwd=BACKEND, env=env, creationflags=flags, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        os._exit(0)
    os.chdir(BACKEND)
    os.execve(sys.executable, args, env)  # тот же процесс и терминал, порт освобождается при exec


def wait_for_exit(pid: int, timeout: float) -> None:
    if os.name == "nt":  # os.kill(pid, 0) на Windows не проверяет процесс, а завершает его
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if handle:
            kernel32.WaitForSingleObject(handle, int(timeout * 1000))
            kernel32.CloseHandle(handle)
        return
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            os.kill(pid, 0)
        except OSError:
            return
        time.sleep(0.3)


def finish_pending() -> None:
    """При старте: дождаться старого процесса и доставить Python-зависимости после обновления.
    Только стандартная библиотека — вызывается до импорта зависимостей."""
    global BOOT_ENV
    pid = os.environ.pop("OMNEX_RESTART_AFTER_PID", "")
    BOOT_ENV = dict(os.environ)
    if pid.isdigit():
        wait_for_exit(int(pid), 30)
    if not PENDING.exists():
        return
    try:
        task = json.loads(PENDING.read_text("utf-8"))
    except ValueError:
        task = {}
    if task.get("pip"):
        print("OMNEX: устанавливаю Python-зависимости после обновления…", flush=True)
        subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "-r",
                        str(BACKEND / "requirements.txt")], cwd=BACKEND, stdin=subprocess.DEVNULL)
    PENDING.unlink(missing_ok=True)
