"""Публикация через Cloudflare: именованный туннель для своего домена или временный адрес trycloudflare."""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import socket
import stat
import urllib.request
from pathlib import Path

from . import ui
from .system import LINUX, MAC, WINDOWS

RELEASES = "https://github.com/cloudflare/cloudflared/releases/latest/download/"
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def find() -> str | None:
    candidates = [shutil.which("cloudflared") or "", str(Path.home() / ".local" / "bin" / "cloudflared"),
                  r"C:\Program Files (x86)\cloudflared\cloudflared.exe", r"C:\Program Files\cloudflared\cloudflared.exe",
                  "/opt/homebrew/bin/cloudflared", "/usr/local/bin/cloudflared"]
    return next((c for c in candidates if c and Path(c).is_file()), None)


def install() -> str:
    found = find()
    if found:
        return found
    ui.info("Устанавливаю cloudflared…")
    if WINDOWS:
        ui.run(["winget", "install", "-e", "--id", "Cloudflare.cloudflared", "--accept-source-agreements",
                "--accept-package-agreements"], check=False)
    elif MAC:
        ui.run(["brew", "install", "cloudflared"], check=False)
    elif LINUX:
        arch = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(platform.machine().lower())
        if not arch:
            raise RuntimeError(f"Нет сборки cloudflared для {platform.machine()}")
        target = Path.home() / ".local" / "bin" / "cloudflared"
        target.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(RELEASES + f"cloudflared-linux-{arch}", timeout=120) as response:
            target.write_bytes(response.read())
        target.chmod(target.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    found = find()
    if not found:
        raise RuntimeError("cloudflared не установился; поставьте его вручную и запустите мастер снова")
    ui.ok(f"cloudflared: {found}")
    return found


def config_text(tunnel_id: str, credentials: Path, domain: str, port: int) -> str:
    return (f"tunnel: {tunnel_id}\n"
            f"credentials-file: {json.dumps(str(credentials))}\n"
            "ingress:\n"
            f"  - hostname: {domain}\n"
            f"    service: http://127.0.0.1:{port}\n"
            "  - service: http_status:404\n")


def tunnel_id_from(output: str) -> str | None:
    found = UUID_RE.search(output)
    return found[0] if found else None


def named_tunnel(domain: str, port: int, data_dir: Path) -> dict[str, str]:
    """Вход в Cloudflare, создание туннеля, DNS-запись и конфигурация. Возвращает значения для .env."""
    binary = install()
    cert = Path(os.getenv("TUNNEL_ORIGIN_CERT") or Path.home() / ".cloudflared" / "cert.pem")
    if not cert.exists():
        ui.info("Сейчас откроется вход в Cloudflare: выберите зону (домен), к которой подключить приложение.")
        ui.info(ui.dim("Если браузер не открылся — перейдите по ссылке из вывода ниже."))
        ui.run([binary, "tunnel", "login"])
    name = f"omnex-{re.sub(r'[^a-z0-9-]+', '-', socket.gethostname().lower())}-{domain.split('.')[0]}"[:60]
    listing = ui.run([binary, "tunnel", "list", "--output", "json"], quiet=True, check=False).stdout or "[]"
    try:
        existing = next((t for t in json.loads(listing[listing.find("["):]) if t.get("name") == name), None)
    except ValueError:
        existing = None
    if existing:
        tunnel_id = existing["id"]
        ui.ok(f"Туннель {name} уже есть, использую его")
    else:
        tunnel_id = tunnel_id_from(ui.run([binary, "tunnel", "create", name], quiet=True).stdout or "")
        if not tunnel_id:
            raise RuntimeError("cloudflared не сообщил идентификатор туннеля")
        ui.ok(f"Создан туннель {name}")
    source = cert.parent / f"{tunnel_id}.json"
    folder = data_dir / "cloudflare"
    folder.mkdir(parents=True, exist_ok=True)
    credentials = folder / f"{tunnel_id}.json"
    if source.exists():
        shutil.copy2(source, credentials)
    if not credentials.exists():
        raise RuntimeError(f"Нет файла ключей туннеля {source}. Удалите туннель {name} в Cloudflare и повторите.")
    ui.run([binary, "tunnel", "route", "dns", "--overwrite-dns", tunnel_id, domain], quiet=True)
    ui.ok(f"DNS: {domain} → туннель {name}")
    (folder / "config.yml").write_text(config_text(tunnel_id, credentials, domain, port), "utf-8")
    return {"EXPOSURE_MODE": "cloudflare", "PUBLIC_URL": f"https://{domain}", "CLOUDFLARED_PATH": binary}


def quick_tunnel() -> dict[str, str]:
    return {"EXPOSURE_MODE": "quick-tunnel", "PUBLIC_URL": "", "CLOUDFLARED_PATH": install()}
