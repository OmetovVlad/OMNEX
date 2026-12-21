"""Argus — диспетчер задач Windows (github.com/Ray-lea/Argus) как встроенная интеграция Omnex.

Виджет в колонке инструментов и MCP для агентов читают данные через мост `argus.exe --mcp`. Мост
спрашивает запущенный Argus по локальному каналу, только для того же пользователя Windows и только
на чтение; в настройках Argus для этого включают «Доступ для ИИ». Сам Argus ставится по желанию:
портативная копия в папку данных Omnex (без прав администратора) или полный установщик с GitHub.
"""
from __future__ import annotations

import collections
import hashlib
import json
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Literal
from urllib.request import Request as UrlRequest, urlopen

import psutil
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from . import addons, marketplace
from .argus_processes import Processes

router = APIRouter(prefix="/api/argus")
REPO = "Ray-lea/Argus"
HOMEPAGE = f"https://github.com/{REPO}"
MIN_BUILD = 19045  # Windows 10 22H2 — минимум для Argus
PROTOCOL = "2025-06-18"
ASSET_SIZE = 256 * 1024 * 1024
IDLE_SECONDS = 60  # мост закрывается, если виджет давно не спрашивал
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
DETACHED = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
BREAKAWAY = 0x01000000  # CREATE_BREAKAWAY_FROM_JOB: Argus не закрывается вместе с Omnex
DEFAULTS = {"enabled": False, "mcp": True, "autostart": True}
SORTS = ("cpu", "memory", "gpu", "disk", "network")
# Почему мост не ответил: начало его фразы → состояние для интерфейса.
REFUSALS = (
    ("Argus is not running", "stopped"),
    ("AI access is turned off", "access_off"),
    ("Argus is busy", "busy"),
    ("Argus did not answer", "denied"),
    ("Argus answered in a form", "outdated"),
    ("Argus has not taken its first sample", "starting"),
    ("Argus is being updated", "updating"),
)

_lock = threading.RLock()
_root: Path | None = None


def configure(data_dir: Path) -> None:
    global _root
    _root = data_dir / "argus"
    _root.mkdir(parents=True, exist_ok=True)
    if mcp_servers not in addons.local_providers:
        addons.local_providers.append(mcp_servers)


def _dir() -> Path:
    if _root is None:
        raise RuntimeError("argus.configure() не вызван")
    return _root


# --- настройки ---

def settings() -> dict:
    try:
        data = json.loads((_dir() / "settings.json").read_text("utf-8"))
    except (OSError, ValueError):
        data = {}
    return {key: bool(data.get(key, value)) for key, value in DEFAULTS.items()}


def _save_settings(values: dict) -> None:
    path = _dir() / "settings.json"
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(values, stream)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def unsupported() -> str | None:
    """Почему Argus здесь не работает; None — работает."""
    if os.name != "nt":
        return "Argus работает только на Windows, а Omnex запущен на другой системе."
    if sys.getwindowsversion().build < MIN_BUILD:
        return "Argus нужна Windows 10 22H2 или новее."
    return None


# --- где лежит Argus ---

def _arch() -> str:
    machine = os.environ.get("PROCESSOR_ARCHITEW6432") or os.environ.get("PROCESSOR_ARCHITECTURE", "")
    return "arm64" if machine.upper() == "ARM64" else "x64"


def portable_path() -> Path:
    return _dir() / "argus.exe"


def _registry_install() -> Path | None:
    """Установленный Argus: запись установщика NSIS в «Приложениях» (для всех или для текущего пользователя)."""
    try:
        import winreg
    except ImportError:
        return None
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(hive, r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Argus") as key:
                folder = str(winreg.QueryValueEx(key, "InstallLocation")[0]).strip().strip('"')
                try:
                    binary = str(winreg.QueryValueEx(key, "MainBinaryName")[0]).strip() or "argus.exe"
                except OSError:
                    binary = "argus.exe"
        except OSError:
            continue
        path = Path(folder) / Path(binary).name
        if folder and path.is_file():
            return path
    return None


def find_app() -> dict | None:
    """Полная установка важнее портативной копии: у неё обновления и меню «Пуск»."""
    if os.name != "nt":
        return None
    installed = _registry_install()
    if installed is None:
        for base in {os.environ.get("ProgramW6432"), os.environ.get("ProgramFiles")} - {None}:
            candidate = Path(base) / "Argus" / "argus.exe"
            if candidate.is_file():
                installed = candidate
                break
    if installed is not None:
        return {"path": installed, "kind": "installed"}
    if portable_path().is_file():
        return {"path": portable_path(), "kind": "portable"}
    return None


def _version(path: Path) -> str | None:
    try:
        import win32api
        info = win32api.GetFileVersionInfo(str(path), "\\")
        ms, ls = info["FileVersionMS"], info["FileVersionLS"]
        return f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}"
    except Exception:
        return None


def _processes() -> list[psutil.Process]:
    """Запущенные экземпляры Argus этого пользователя (мост `--mcp` не в счёт)."""
    me = psutil.Process().username()
    found = []
    for proc in psutil.process_iter(["name", "username", "cmdline"]):
        try:
            if (proc.info["name"] or "").lower() != "argus.exe" or proc.info["username"] != me:
                continue
            if "--mcp" in (proc.info["cmdline"] or []):
                continue
            found.append(proc)
        except (psutil.Error, OSError):
            continue
    return found


# --- мост MCP ---

class BridgeError(Exception):
    pass


class Unavailable(Exception):
    def __init__(self, state: str, message: str):
        super().__init__(message)
        self.state, self.message = state, message


def state_of(text: str) -> str:
    return next((state for prefix, state in REFUSALS if prefix in text), "error")


class Bridge:
    """Один процесс `argus.exe --mcp`: JSON-RPC построчно через stdin/stdout."""

    @staticmethod
    def command(exe: Path) -> list[str]:
        return [str(exe), "--mcp"]

    def __init__(self, exe: Path):
        self.exe = exe
        self.proc = subprocess.Popen(self.command(exe), cwd=exe.parent, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
        self.replies: queue.Queue[dict | None] = queue.Queue()
        self.errors: collections.deque[str] = collections.deque(maxlen=20)
        self.next_id = 0
        self.used = time.monotonic()
        threading.Thread(target=self._pump, daemon=True, name="argus-bridge-out").start()
        threading.Thread(target=self._drain, daemon=True, name="argus-bridge-err").start()
        try:
            self.request("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                        "clientInfo": {"name": "omnex", "version": "1"}}, timeout=15)
            self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        except BridgeError:
            self.close()
            raise

    def _pump(self) -> None:
        assert self.proc.stdout
        with self.proc.stdout:
            for line in self.proc.stdout:
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                if isinstance(message, dict) and "id" in message:
                    self.replies.put(message)
        self.replies.put(None)

    def _drain(self) -> None:
        assert self.proc.stderr
        with self.proc.stderr:
            for line in self.proc.stderr:
                self.errors.append(line.decode("utf-8", "replace").strip())

    def _send(self, message: dict) -> None:
        try:
            assert self.proc.stdin
            self.proc.stdin.write((json.dumps(message) + "\n").encode("utf-8"))
            self.proc.stdin.flush()
        except (OSError, ValueError) as exc:
            raise BridgeError(self._why("Мост Argus закрылся.")) from exc

    def _why(self, fallback: str) -> str:
        return next((line for line in reversed(self.errors) if line), fallback)

    def request(self, method: str, params: dict, timeout: float = 10) -> dict:
        self.next_id += 1
        ident = self.next_id
        self._send({"jsonrpc": "2.0", "id": ident, "method": method, "params": params})
        deadline = time.monotonic() + timeout
        while True:
            try:
                reply = self.replies.get(timeout=max(0.05, deadline - time.monotonic()))
            except queue.Empty:
                raise BridgeError("Argus не ответил вовремя.") from None
            if reply is None:
                time.sleep(0.05)  # stderr дочитывается параллельно
                raise BridgeError(self._why("Мост Argus завершился."))
            if reply.get("id") != ident:
                continue
            if "error" in reply:
                raise BridgeError(str(reply["error"].get("message") or reply["error"]))
            self.used = time.monotonic()
            return reply.get("result") or {}

    def call(self, tool: str, arguments: dict) -> tuple[bool, str]:
        result = self.request("tools/call", {"name": tool, "arguments": arguments})
        text = "".join(part.get("text", "") for part in result.get("content", []) if isinstance(part, dict))
        return not result.get("isError"), text

    @property
    def alive(self) -> bool:
        return self.proc.poll() is None

    def close(self) -> None:
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
            self.proc.wait(2)
        except (OSError, subprocess.TimeoutExpired):
            self.proc.kill()


_bridge: Bridge | None = None
_bridge_lock = threading.Lock()
_reaper: threading.Thread | None = None


def _reap() -> None:
    global _bridge
    while True:
        time.sleep(15)
        with _bridge_lock:
            if _bridge and time.monotonic() - _bridge.used > IDLE_SECONDS:
                _bridge.close()
                _bridge = None


def close_bridge() -> None:
    global _bridge
    with _bridge_lock:
        if _bridge:
            _bridge.close()
            _bridge = None


def ask(exe: Path, tool: str, arguments: dict) -> object:
    """Ответ инструмента Argus как JSON; Unavailable — почему ответа нет."""
    global _bridge, _reaper
    with _bridge_lock:
        if _reaper is None:
            _reaper = threading.Thread(target=_reap, daemon=True, name="argus-bridge-reaper")
            _reaper.start()
        for attempt in range(2):
            try:
                if _bridge is None or not _bridge.alive or _bridge.exe != exe:
                    if _bridge:
                        _bridge.close()
                    _bridge = None
                    _bridge = Bridge(exe)
                ok, text = _bridge.call(tool, arguments)
            except (BridgeError, OSError) as exc:
                if _bridge:
                    _bridge.close()
                _bridge = None
                if attempt:
                    raise Unavailable(state_of(str(exc)), str(exc)) from None
                continue
            if ok:
                try:
                    return json.loads(text)
                except ValueError:
                    raise Unavailable("error", "Argus ответил в непонятном формате.") from None
            state = state_of(text)
            if state == "busy" and not attempt:
                time.sleep(0.25)
                continue
            raise Unavailable(state, text)
    raise Unavailable("error", "Argus не ответил.")


# --- запуск ---

def launch(path: Path, hidden: bool) -> None:
    """Argus в трее (`--hidden`) или с окном. Отдельно от Omnex, чтобы пережить его перезапуск."""
    args = [str(path)] + (["--hidden"] if hidden else [])
    options = {"cwd": path.parent, "stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
               "stderr": subprocess.DEVNULL, "close_fds": True}
    try:
        subprocess.Popen(args, creationflags=DETACHED | BREAKAWAY, **options)
    except OSError:
        # Задание планировщика может запрещать выход из job-объекта — тогда обычный запуск.
        subprocess.Popen(args, creationflags=DETACHED, **options)


def autostart() -> None:
    """При старте Omnex: если виджет включён, поднять Argus в трее."""
    if unsupported():
        return
    prefs = settings()
    app = find_app()
    if not (prefs["enabled"] and prefs["autostart"] and app) or _processes():
        return
    try:
        launch(app["path"], hidden=True)
    except OSError:
        pass


# --- установка с GitHub ---

_job: dict | None = None
_latest: tuple[float, dict] | None = None


def latest_release(force: bool = False) -> dict:
    """Последний релиз Argus: версия и файлы для этой архитектуры (кеш 10 минут)."""
    global _latest
    if not force and _latest and time.monotonic() - _latest[0] < 600:
        return _latest[1]
    data = marketplace._github_json(f"/repos/{REPO}/releases/latest")
    tag = str(data.get("tag_name") or "")
    version = tag.lstrip("v")
    assets = {a.get("name"): a for a in data.get("assets", []) if isinstance(a, dict)}
    arch = _arch()
    release = {"version": version, "url": data.get("html_url") or f"{HOMEPAGE}/releases/latest",
               "portable": assets.get(f"Argus_{version}_{arch}.exe"),
               "setup": assets.get(f"Argus_{version}_{arch}-setup.exe"),
               "sums": assets.get("SHA256SUMS.txt")}
    _latest = (time.monotonic(), release)
    return release


def _expected_hash(asset: dict, sums: dict | None) -> str:
    digest = str(asset.get("digest") or "")
    if re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        return digest.split(":", 1)[1]
    if sums and sums.get("browser_download_url"):
        with urlopen(UrlRequest(sums["browser_download_url"], headers={"User-Agent": "Omnex"}), timeout=30) as response:
            text = response.read(64 * 1024).decode("utf-8", "replace")
        for line in text.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[-1].lstrip("*") == asset["name"] and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
                return parts[0].lower()
    raise RuntimeError("В релизе Argus нет контрольной суммы файла — установка отменена.")


def _download(asset: dict, target: Path, expected: str) -> None:
    size = int(asset.get("size") or 0)
    if not 0 < size <= ASSET_SIZE:
        raise RuntimeError("Неожиданный размер файла Argus.")
    part = target.with_name(target.name + ".part")
    digest = hashlib.sha256()
    done = 0
    request = UrlRequest(asset["browser_download_url"], headers={"User-Agent": "Omnex", "Accept": "application/octet-stream"})
    try:
        with urlopen(request, timeout=60) as response, open(part, "wb") as out:
            while chunk := response.read(256 * 1024):
                done += len(chunk)
                if done > size:
                    raise RuntimeError("Файл Argus больше заявленного.")
                digest.update(chunk)
                out.write(chunk)
                _progress(done / size)
        if done != size:
            raise RuntimeError("Файл Argus скачался не полностью.")
        if digest.hexdigest() != expected:
            raise RuntimeError("Контрольная сумма Argus не совпала — файл удалён.")
        os.replace(part, target)
    finally:
        part.unlink(missing_ok=True)


def _progress(value: float) -> None:
    with _lock:
        if _job:
            _job["progress"] = round(min(1.0, value), 3)


def _stage(stage: str, **extra) -> None:
    with _lock:
        if _job:
            _job.update(stage=stage, **extra)


def _install(mode: str) -> None:
    try:
        release = latest_release(force=True)
        asset = release[mode]
        if not asset:
            raise RuntimeError(f"В релизе Argus {release['version']} нет файла для {_arch()}.")
        expected = _expected_hash(asset, release["sums"])
        _stage("download", version=release["version"])
        if mode == "portable":
            _download(asset, portable_path(), expected)
            _stage("done", progress=1.0)
            addons.on_change()  # теперь есть что подключить агентам как MCP
            launch(portable_path(), hidden=True)
        else:
            setup = _dir() / asset["name"]
            _download(asset, setup, expected)
            # Установщик просит права администратора: окно UAC и мастер установки появятся на этом ПК.
            os.startfile(str(setup))  # type: ignore[attr-defined]
            _stage("setup", progress=1.0)
    except HTTPException as exc:
        _stage("error", error=str(exc.detail))
    except Exception as exc:  # noqa: BLE001 — причину покажем в интерфейсе
        _stage("error", error=str(exc) or type(exc).__name__)


# --- API ---

_seen_app: str | None = None


def status() -> dict:
    global _seen_app
    reason = unsupported()
    prefs = settings()
    app = None if reason else find_app()
    with _lock:
        job = dict(_job) if _job else None
        # Argus поставили или удалили вне Omnex (например, мастером установки) — Codex подхватит MCP заново.
        path = str(app["path"]) if app else None
        if path != _seen_app:
            _seen_app = path
            addons.on_change()
    return {
        "supported": reason is None, "reason": reason, "homepage": HOMEPAGE, **prefs,
        "app": {"path": str(app["path"]), "kind": app["kind"], "version": _version(app["path"])} if app else None,
        "running": bool(app) and bool(_processes()),
        "install": job,
    }


@router.get("")
def get_status() -> dict:
    return status()


class SettingsIn(BaseModel):
    enabled: bool | None = None
    mcp: bool | None = None
    autostart: bool | None = None


@router.put("")
def put_settings(body: SettingsIn) -> dict:
    if body.enabled and (reason := unsupported()):
        raise HTTPException(409, reason)
    with _lock:
        prefs = settings()
        for key in DEFAULTS:
            value = getattr(body, key)
            if value is not None:
                prefs[key] = value
        _save_settings(prefs)
    if not prefs["enabled"]:
        close_bridge()
    elif body.enabled:
        autostart()
    addons.on_change()  # Codex перезапустит app-server и подхватит или уберёт MCP Argus
    return status()


class InstallIn(BaseModel):
    mode: Literal["portable", "setup"]


@router.post("/install")
def install(body: InstallIn) -> dict:
    global _job
    if reason := unsupported():
        raise HTTPException(409, reason)
    if body.mode == "portable" and any(_same(p, portable_path()) for p in _processes()):
        raise HTTPException(409, "Портативный Argus запущен — закройте его в трее и повторите обновление.")
    with _lock:
        if _job and _job["stage"] in ("prepare", "download"):
            raise HTTPException(409, "Argus уже скачивается.")
        _job = {"mode": body.mode, "stage": "prepare", "progress": 0.0, "version": None, "error": None}
        prefs = settings()
        if not prefs["enabled"]:
            prefs["enabled"] = True
            _save_settings(prefs)
            addons.on_change()
    threading.Thread(target=_install, args=(body.mode,), daemon=True, name="argus-install").start()
    return status()


def _same(proc: psutil.Process, path: Path) -> bool:
    try:
        return Path(proc.exe()).resolve() == path.resolve()
    except (psutil.Error, OSError):
        return False


class LaunchIn(BaseModel):
    window: bool = False


@router.post("/launch")
def start(body: LaunchIn) -> dict:
    if reason := unsupported():
        raise HTTPException(409, reason)
    app = find_app()
    if not app:
        raise HTTPException(404, "Argus не установлен.")
    # Уже запущенный Argus по второму запуску без флагов показывает своё окно.
    if body.window or not _processes():
        try:
            launch(app["path"], hidden=not body.window)
        except OSError as exc:
            raise HTTPException(500, f"Не удалось запустить Argus: {exc}") from None
    return status()


@router.get("/release")
def release() -> dict:
    data = latest_release()
    return {"version": data["version"], "url": data["url"]}


_cache: dict[str, tuple[float, dict]] = {}


@router.get("/snapshot")
def snapshot(sort: Literal["cpu", "memory", "gpu", "disk", "network"] = "cpu") -> dict:
    """Сейчас: обзор системы и самые нагруженные программы. Состояние вместо ошибки — панель его покажет."""
    if reason := unsupported():
        return {"state": "unsupported", "message": reason}
    if not settings()["enabled"]:
        return {"state": "disabled", "message": "Виджет Argus выключен."}
    app = find_app()
    if not app:
        return {"state": "missing", "message": "Argus не установлен."}
    cached = _cache.get(sort)
    if cached and time.monotonic() - cached[0] < 1.0:
        return cached[1]
    try:
        overview = ask(app["path"], "get_overview", {})
        top = ask(app["path"], "list_processes", {"sortBy": sort, "limit": 8, "byName": True})
        result = {"state": "ok", "overview": overview, "top": top}
    except Unavailable as exc:
        result = {"state": exc.state, "message": exc.message}
    _cache[sort] = (time.monotonic(), result)
    return result


def _process_access() -> Processes:
    if reason := unsupported():
        raise HTTPException(409, reason)
    if not settings()["enabled"]:
        raise HTTPException(403, "Виджет Argus выключен.")
    app = find_app()
    if not app:
        raise HTTPException(409, "Argus не установлен.")
    # Не использовать кеш снимков, если пользователь уже выключил доступ в Argus.
    try:
        ask(app["path"], "get_overview", {})
    except Unavailable:
        raise HTTPException(409, "Проверьте, что Argus запущен и доступ для ИИ включён.") from None
    return Processes()


@router.get("/processes")
def processes() -> list[dict]:
    return _process_access().rows()


class StopProcessIn(BaseModel, extra="forbid", strict=True):
    pid: int = Field(gt=4, le=0xFFFFFFFF)
    name: str = Field(min_length=1, max_length=255)
    started: str = Field(pattern=r"^[0-9]{1,20}$")
    confirmed: bool


@router.post("/processes/stop")
def stop_process(body: StopProcessIn) -> dict:
    if not body.confirmed:
        raise HTTPException(400, "Подтвердите завершение процесса.")
    _process_access().stop(body.pid, body.name, body.started)
    _cache.clear()
    return {"stopped": body.pid}


def mcp_servers() -> list[dict]:
    """MCP Argus для Claude и Codex: stdio-мост установленного Argus, если виджет и MCP включены."""
    if _root is None or unsupported():
        return []
    prefs = settings()
    app = find_app() if prefs["enabled"] and prefs["mcp"] else None
    return [{"name": "argus", "command": str(app["path"]), "args": ["--mcp"]}] if app else []
