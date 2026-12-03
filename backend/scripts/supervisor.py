"""Супервизор WebApp: туннель Cloudflare + бэкенд, перезапуск при падении, новая ссылка — в Telegram.

Запускается при входе в систему: Планировщиком Windows (pythonw), systemd --user на Linux
или launchd на macOS (шаблоны в deploy/). Один экземпляр: второй запуск сразу выходит.

    python scripts/supervisor.py
"""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from dotenv import dotenv_values  # noqa: E402

from app.setup import update_env  # noqa: E402

PY = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
if not PY.exists():
    PY = Path(sys.executable)
CF_LOG = ROOT / "cloudflared.log"
NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def cloudflared() -> str:
    """cloudflared из CLOUDFLARED_PATH, PATH или стандартных мест установки."""
    configured = (os.getenv("CLOUDFLARED_PATH") or env().get("CLOUDFLARED_PATH") or "").strip()
    candidates = [configured, shutil.which("cloudflared") or "",
                  r"C:\Program Files (x86)\cloudflared\cloudflared.exe", r"C:\Program Files\cloudflared\cloudflared.exe",
                  "/opt/homebrew/bin/cloudflared", "/usr/local/bin/cloudflared", "/usr/bin/cloudflared"]
    found = next((c for c in candidates if c and Path(c).is_file()), None)
    if not found:
        raise RuntimeError("cloudflared не найден: установите его или задайте CLOUDFLARED_PATH в .env")
    return found


TEST = bool(os.getenv("SUPERVISOR_TEST"))  # проверка: свой порт, без записи .env и без Telegram
LOG = open(ROOT / "supervisor.log", "a", encoding="utf-8-sig", buffering=1)  # с BOM — PowerShell 5.1 читает без кракозябр


def log(*a) -> None:
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, file=LOG)


def env() -> dict:
    return dotenv_values(ROOT / ".env")


def port() -> int:
    return int(os.getenv("PORT") or env().get("PORT") or 8787)


def tg(method: str, **params) -> None:
    e = env()
    token = (e.get("TELEGRAM_BOT_TOKEN") or "").strip()
    if not token:
        return
    try:
        req = urllib.request.Request(f"https://api.telegram.org/bot{token}/{method}", data=json.dumps(params).encode(),
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=20).read()
    except Exception as ex:
        log("telegram", method, "ошибка:", ex)


def update_menu(url: str) -> None:
    ids = [int(x) for x in (env().get("TELEGRAM_ALLOWED_IDS") or "").split(",") if x.strip()]
    for uid in ids:
        tg("setChatMenuButton", chat_id=uid, menu_button={"type": "web_app", "text": "Claude", "web_app": {"url": url}})


def announce(url: str) -> None:
    update_menu(url)
    ids = [int(x) for x in (env().get("TELEGRAM_ALLOWED_IDS") or "").split(",") if x.strip()]
    for uid in ids:
        tg("sendMessage", chat_id=uid, text=f"🔄 WebApp перезапущен, новый адрес:\n{url}",
           reply_markup={"inline_keyboard": [[{"text": "Открыть Claude", "web_app": {"url": url}}]]})


class Tunnel:
    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.url = ""

    def start(self) -> str:
        global CF_LOG
        if TEST:
            CF_LOG = ROOT / "cloudflared-test.log"
        CF_LOG.unlink(missing_ok=True)
        self.proc = subprocess.Popen([cloudflared(), "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port()}",
                                      "--logfile", str(CF_LOG)], creationflags=NO_WINDOW,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(90):
            time.sleep(1)
            m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", CF_LOG.read_text("utf-8", "ignore")) \
                if CF_LOG.exists() else None
            if m:
                self.url = m.group(0)
                log("туннель:", self.url)
                return self.url
        raise RuntimeError("cloudflared не выдал адрес за 90 с")

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def stop(self) -> None:
        if self.alive():
            self.proc.terminate()


class Backend:
    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None

    def start(self) -> None:
        # Без переменных из .env: супервизор прочитал их при старте, и бэкенд унаследовал бы устаревший
        # ALLOWED_ORIGINS (load_dotenv не перезаписывает уже заданные переменные). Пусть читает .env сам.
        keys = set(env())
        if TEST:
            keys.discard("PORT")
        child_env = {k: v for k, v in os.environ.items() if k not in keys}
        # После обновления из интерфейса бэкенд просто завершается — перезапуск делает супервизор.
        child_env["OMNEX_SUPERVISED"] = "1"
        self.proc = subprocess.Popen([str(PY), "-m", "app"], cwd=ROOT, creationflags=NO_WINDOW, env=child_env,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        log("бэкенд запущен, pid", self.proc.pid)

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def stop(self) -> None:
        if self.alive():
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()


def healthy(url: str) -> bool:
    try:
        with urllib.request.urlopen(urllib.request.Request(url + "/api/health", headers={"User-Agent": "supervisor"}),
                                    timeout=15) as r:
            return r.status == 200
    except Exception:
        return False


def serve_external() -> None:
    settings = env()
    url = (settings.get("EXTERNAL_PUBLIC_URL") or settings.get("PUBLIC_URL") or "").strip().rstrip("/")
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment:
        raise ValueError("Для external задайте EXTERNAL_PUBLIC_URL=https://ваш-домен без пути")
    origins = [x.strip().rstrip("/") for x in (settings.get("ALLOWED_ORIGINS") or "").split(",") if x.strip()]
    if url not in origins:
        origins.append(url)
    update_env({"PUBLIC_URL": url, "ALLOWED_ORIGINS": ",".join(origins), "COOKIE_SECURE": "true"})
    log("постоянный адрес:", url, "— внешний HTTPS-прокси, без Cloudflare")
    # With a fixed URL, BotFather owns the menu button, including its title.
    # A per-chat menu would override the user's BotFather settings.
    keep_backend("постоянный адрес сохраняется")


def data_dir(settings: dict) -> Path:
    folder = Path(settings.get("DATA_DIR") or "data")
    return folder if folder.is_absolute() else ROOT / folder


def ssh_binary() -> str:
    candidates = [shutil.which("ssh") or "", r"C:\Windows\System32\OpenSSH\ssh.exe"]
    found = next((c for c in candidates if c and Path(c).is_file()), None)
    if not found:
        raise RuntimeError("ssh не найден: установите клиент OpenSSH")
    return found


def ssh_command(settings: dict) -> list[str]:
    """Обратный туннель: порт на VPS (только 127.0.0.1) → локальный бэкенд. Ключ и отпечаток сервера — от мастера."""
    folder = data_dir(settings) / "tunnel"
    known = str(folder / "known_hosts").replace("\\", "/")
    return [ssh_binary(), "-N", "-T", "-i", str(folder / "id_ed25519"), "-p", settings.get("TUNNEL_SSH_PORT") or "22",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ExitOnForwardFailure=yes",
            "-o", "ServerAliveInterval=20", "-o", "ServerAliveCountMax=3",
            "-o", "StrictHostKeyChecking=yes", "-o", f'UserKnownHostsFile="{known}"',
            "-R", f"127.0.0.1:{settings['TUNNEL_REMOTE_PORT']}:127.0.0.1:{port()}",
            f"{settings.get('TUNNEL_SSH_USER') or 'omnex-tunnel'}@{settings['TUNNEL_SSH_HOST']}"]


def cloudflare_command(settings: dict) -> list[str]:
    config = data_dir(settings) / "cloudflare" / "config.yml"
    if not config.exists():
        raise RuntimeError(f"Нет {config}: запустите мастер установки (шаг publish)")
    return [cloudflared(), "tunnel", "--no-autoupdate", "--config", str(config), "run"]


def serve_tunnel(kind: str) -> None:
    """Постоянный адрес через свой туннель (ssh-tunnel или cloudflare): держит бэкенд и туннель, проверяет адрес."""
    settings = env()
    url = (settings.get("PUBLIC_URL") or "").rstrip("/")
    command = ssh_command(settings) if kind == "ssh-tunnel" else cloudflare_command(settings)
    log(f"режим {kind}: {url}")
    backend = Backend()
    backend.start()
    tunnel: subprocess.Popen | None = None
    output = open(ROOT / "tunnel.log", "a", encoding="utf-8", buffering=1)
    delay, started, last_check, fails = 5, 0.0, time.time(), 0
    while True:
        if not backend.alive():
            log("бэкенд остановлен (код %s) — перезапускаю" % backend.proc.returncode)
            time.sleep(1)
            backend.start()
        if tunnel is None or tunnel.poll() is not None:
            if tunnel is not None:
                log(f"туннель завершился (код {tunnel.returncode}) — перезапуск через {delay} с, подробности в tunnel.log")
                time.sleep(delay)
                delay = min(delay * 2, 120)
            tunnel = subprocess.Popen(command, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=output,
                                      stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
            started = time.time()
            log("туннель запущен, pid", tunnel.pid)
        elif time.time() - started > 60:
            delay = 5
        if url and time.time() - last_check > 120:
            last_check = time.time()
            fails = 0 if healthy(url) else fails + 1
            if fails >= 3:
                log("адрес не отвечает 6 минут — перезапускаю туннель")
                fails = 0
                tunnel.kill()
        time.sleep(5)


def keep_backend(note: str) -> None:
    """Держит бэкенд запущенным без туннеля."""
    backend = Backend()
    backend.start()
    while True:
        time.sleep(2)
        if not backend.alive():
            log(f"бэкенд остановлен (код {backend.proc.returncode}) — перезапускаю,", note)
            time.sleep(1)
            backend.start()


def main() -> None:
    # один экземпляр на машину
    lock = socket.socket()
    try:
        lock.bind(("127.0.0.1", 8785 if TEST else 8786))
    except OSError:
        return
    log("супервизор запущен")
    mode = (env().get("EXPOSURE_MODE") or "quick-tunnel").strip()
    if mode not in ("local", "quick-tunnel", "external", "ssh-tunnel", "cloudflare"):
        raise ValueError("EXPOSURE_MODE должен быть local, quick-tunnel, ssh-tunnel, cloudflare или external")
    if mode == "external" and not TEST:
        serve_external()
        return
    if mode in ("ssh-tunnel", "cloudflare") and not TEST:
        serve_tunnel(mode)
        return
    if mode == "local" and not TEST:
        log("локальный режим: только http://127.0.0.1:%s, без туннеля" % port())
        keep_backend("доступ только с этого компьютера")
        return
    tunnel, backend = Tunnel(), Backend()

    def bring_up_tunnel() -> None:
        url = tunnel.start()
        if not TEST:
            update_env({"ALLOWED_ORIGINS": url, "PUBLIC_URL": url, "COOKIE_SECURE": "true"})
        backend.stop()
        backend.start()
        if not TEST:
            announce(url)

    bring_up_tunnel()
    if TEST:
        for _ in range(20):
            time.sleep(3)
            if healthy(tunnel.url):
                print("TEST OK", tunnel.url)
                break
        else:
            print("TEST FAIL", tunnel.url)
        backend.stop()
        tunnel.stop()
        return
    fails, last_check = 0, time.time()
    while True:
        time.sleep(5)
        try:
            if not tunnel.alive():
                log("туннель упал — поднимаю заново")
                bring_up_tunnel()
                continue
            if not backend.alive():
                log("бэкенд упал — перезапускаю")
                time.sleep(2)
                backend.start()
            if time.time() - last_check > 120:
                last_check = time.time()
                fails = 0 if healthy(tunnel.url) else fails + 1
                if fails >= 3:
                    log("туннель не отвечает 6 минут — пересоздаю")
                    fails = 0
                    tunnel.stop()
                    bring_up_tunnel()
        except Exception as ex:
            log("ошибка цикла:", ex)
            time.sleep(30)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # pythonw/служба: без лога ошибку никто не увидит
        log("ошибка запуска:", exc)
        raise
