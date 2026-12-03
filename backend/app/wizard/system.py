"""Системные шаги мастера: интерфейс, браузер для агентов, Claude Code и Codex."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from . import ui

BACKEND = Path(__file__).resolve().parents[2]
REPO = BACKEND.parent
WINDOWS = os.name == "nt"
MAC = sys.platform == "darwin"
LINUX = not WINDOWS and not MAC


def venv_python(gui: bool = False) -> Path:
    if WINDOWS:
        return BACKEND / ".venv" / "Scripts" / ("pythonw.exe" if gui else "python.exe")
    return BACKEND / ".venv" / "bin" / "python"


def npm() -> str:
    found = shutil.which("npm.cmd" if WINDOWS else "npm") or shutil.which("npm")
    if not found:
        raise RuntimeError("npm не найден: установите Node.js 20+ и запустите установку снова")
    return found


def has_sudo() -> bool:
    return not WINDOWS and (os.geteuid() == 0 or shutil.which("sudo") is not None)


def sudo(command: list[str]) -> list[str]:
    return command if WINDOWS or os.geteuid() == 0 else ["sudo", *command]


# --- интерфейс ---

def build_frontend() -> None:
    front = REPO / "frontend"
    ui.run([npm(), "ci", "--no-audit", "--no-fund", "--loglevel=error"], cwd=front, quiet=True)
    ui.run([npm(), "run", "build"], cwd=front, quiet=True)
    ui.ok("Интерфейс собран")


# --- браузер для агентов ---

def _browser_launches() -> bool:
    code = ("import asyncio\nfrom playwright.async_api import async_playwright\n"
            "async def main():\n    async with async_playwright() as p:\n"
            "        await (await p.chromium.launch()).close()\nasyncio.run(main())")
    return subprocess.run([str(venv_python()), "-c", code], capture_output=True, timeout=120).returncode == 0


def install_browser() -> bool:
    """True, если встроенный браузер будет работать."""
    if WINDOWS:
        from app.browser_desktop import installed_browser

        if installed_browser("msedge") or installed_browser("chrome"):
            ui.ok("Браузер для агентов: установленный Microsoft Edge/Chrome")
            return True
    ui.run([venv_python(), "-m", "playwright", "install", "chromium"], quiet=True, check=False)
    if _browser_launches():
        ui.ok("Браузер для агентов (Chromium) запускается")
        return True
    if LINUX and has_sudo() and shutil.which("apt-get"):
        ui.warn("Chromium не запускается: не хватает системных библиотек.")
        if ui.confirm("Установить их сейчас (нужен пароль sudo)?"):
            ui.run(sudo(["apt-get", "install", "-y", "-qq", "libatomic1"]), check=False, quiet=True)
            ui.run(sudo([str(venv_python()), "-m", "playwright", "install-deps", "chromium"]), check=False, quiet=True)
            # Без libatomic не запускался и сам загрузчик Playwright — Chromium мог не скачаться.
            ui.run([venv_python(), "-m", "playwright", "install", "chromium"], quiet=True, check=False)
            if _browser_launches():
                ui.ok("Браузер для агентов (Chromium) запускается")
                return True
    ui.warn("Встроенный браузер не заработал. Остальное работает; установку можно повторить позже.")
    return False


# --- Claude Code и Codex ---

def cli_path(engine: str) -> str | None:
    from app.accounts import cli_binary

    try:
        return cli_binary(engine)
    except ValueError:
        return None


def install_cli(engine: str) -> bool:
    if engine == "claude":
        if WINDOWS:
            command = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                       "irm https://claude.ai/install.ps1 | iex"]
        else:
            command = ["bash", "-c", "curl -fsSL https://claude.ai/install.sh | bash"]
    else:
        # В папку пользователя: без sudo и без прав администратора.
        command = [npm(), "install", "-g", "@openai/codex"] if WINDOWS else \
            [npm(), "install", "-g", "--prefix", str(Path.home() / ".local"), "@openai/codex"]
    ui.run(command, check=False)
    found = cli_path(engine)
    if found:
        ui.ok(f"{'Claude Code' if engine == 'claude' else 'Codex'} установлен: {found}")
    else:
        ui.error("Установка не удалась. Попробуйте вручную и запустите мастер ещё раз.")
    return bool(found)


def logged_in(engine: str) -> tuple[bool, str | None]:
    from app.accounts import probe, system_account

    status, email = probe(system_account(engine))
    return status == "ok", email


def login(engine: str) -> bool:
    binary = cli_path(engine)
    if not binary:
        return False
    if engine == "claude":
        command = [binary, "auth", "login"]
    else:
        headless = LINUX and not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY"))
        command = [binary, "login", *(["--device-auth"] if headless else [])]
    ui.info("Откроется вход в аккаунт. Если браузер не открылся — перейдите по ссылке из вывода ниже.")
    ui.run(command, check=False)
    done, email = logged_in(engine)
    if done:
        ui.ok(f"Вход выполнен{': ' + email if email else ''}")
    else:
        ui.warn("Вход не подтвердился. Войти можно позже — в приложении, раздел «Аккаунты».")
    return done
