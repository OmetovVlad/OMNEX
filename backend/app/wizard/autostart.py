"""Автозапуск супервизора при входе в систему и запуск приложения прямо сейчас."""

from __future__ import annotations

import os
import subprocess
import time
import urllib.request
from pathlib import Path

from . import ui
from .system import BACKEND, REPO, WINDOWS, venv_python

SUPERVISOR = BACKEND / "scripts" / "supervisor.py"


def startup_shortcut() -> Path:
    return Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "OMNEX.lnk"


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def install() -> None:
    if WINDOWS:
        # Ярлык в автозагрузке: без прав администратора, запускается при входе пользователя.
        link = startup_shortcut()
        script = (f"$s = (New-Object -ComObject WScript.Shell).CreateShortcut({_ps_quote(str(link))}); "
                  f"$s.TargetPath = {_ps_quote(str(venv_python(gui=True)))}; "
                  f"$s.Arguments = {_ps_quote(chr(34) + str(SUPERVISOR) + chr(34))}; "
                  f"$s.WorkingDirectory = {_ps_quote(str(BACKEND))}; $s.WindowStyle = 7; $s.Save()")
        ui.run(["powershell", "-NoProfile", "-Command", script], quiet=True)
        ui.ok(f"Автозапуск: {link}")
        start()
    else:
        # systemd/launchd: служба сразу и запускается.
        ui.run([str(REPO / "autostart.sh"), "install"])


def start() -> None:
    """Запускает супервизор в фоне, отдельно от окна установки."""
    if WINDOWS:
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        subprocess.Popen([str(venv_python(gui=True)), str(SUPERVISOR)], cwd=BACKEND, creationflags=flags,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        log = open(BACKEND / "supervisor.out.log", "ab")
        subprocess.Popen([str(venv_python()), str(SUPERVISOR)], cwd=BACKEND, start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=log, stderr=log)


def wait_healthy(url: str, timeout: float = 90) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            request = urllib.request.Request(url.rstrip("/") + "/api/health", headers={"User-Agent": "omnex-wizard"})
            with urllib.request.urlopen(request, timeout=10) as response:
                if response.status == 200:
                    return True
        except OSError:
            pass
        time.sleep(2)
    return False
