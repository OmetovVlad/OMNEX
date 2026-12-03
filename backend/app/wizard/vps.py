"""Публикация через свой VPS: nginx + Let's Encrypt на сервере, обратный SSH-туннель с ПК.

На сервере создаётся пользователь omnex-tunnel без оболочки. Его ключ в authorized_keys ограничен
опциями restrict,port-forwarding,permitlisten,permitopen — им можно только открыть один порт на 127.0.0.1.
nginx принимает HTTPS для домена и проксирует на этот порт; ПК держит туннель командой ssh -R.
"""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import os
import random
import re
import shlex
import socket
import subprocess
from dataclasses import dataclass
from pathlib import Path

from . import ui

TUNNEL_USER = "omnex-tunnel"
DOMAIN_RE = re.compile(r"^(?=.{4,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


def valid_domain(value: str) -> str | None:
    return None if DOMAIN_RE.match(value.lower()) else "Нужен домен вида app.example.com, без https:// и пути"


@dataclass
class Server:
    host: str
    port: int
    user: str
    password: str | None = None
    key_path: str | None = None


def key_fingerprint(key) -> str:
    return "SHA256:" + base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=")


def known_hosts_line(host: str, port: int, key) -> str:
    name = host if port == 22 else f"[{host}]:{port}"
    return f"{name} {key.get_name()} {key.get_base64()}\n"


def authorized_keys_line(public_key: str, remote_port: int, domain: str) -> str:
    """Ключ туннеля: только обратный проброс одного порта на 127.0.0.1, без оболочки и прочего.

    port-forwarding разрешает и прямой проброс (-L) — через него ключом можно было бы ходить к внутренним
    сервисам VPS. permitopen оставляет ему единственную цель — порт самого туннеля, ведущий обратно на ПК.
    (permitopen="none" в authorized_keys не поддерживается: sshd отбрасывает такую строку целиком.)
    """
    target = f"127.0.0.1:{remote_port}"
    return f'restrict,port-forwarding,permitlisten="{target}",permitopen="{target}" {public_key.strip()} omnex:{domain}'


def nginx_config(domain: str, remote_port: int, ipv6: bool = True) -> str:
    listen6 = "    listen [::]:80;\n" if ipv6 else ""
    return f"""# OMNEX: {domain} -> обратный SSH-туннель с ПК (127.0.0.1:{remote_port}). Создано мастером установки.
map $http_upgrade $omnex_upgrade_{remote_port} {{
    default upgrade;
    ''      close;
}}

server {{
    listen 80;
{listen6}    server_name {domain};
    client_max_body_size 64m;

    location / {{
        proxy_pass http://127.0.0.1:{remote_port};
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $omnex_upgrade_{remote_port};
        proxy_read_timeout 3600s;
        proxy_send_timeout 3600s;
        proxy_buffering off;
    }}
}}
"""


def generate_key(directory: Path, comment: str) -> str:
    """Создаёт ключ Ed25519 для туннеля (если его ещё нет) и возвращает открытую часть."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    directory.mkdir(parents=True, exist_ok=True)
    private, public = directory / "id_ed25519", directory / "id_ed25519.pub"
    if not private.exists():
        key = Ed25519PrivateKey.generate()
        private.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
                                              serialization.NoEncryption()))
        line = key.public_key().public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH)
        public.write_text(f"{line.decode()} {comment}\n", "ascii")
    protect(private)
    return " ".join(public.read_text("ascii").split()[:2])


def protect(path: Path) -> None:
    """OpenSSH отказывается от ключа, который могут читать другие пользователи."""
    if os.name == "nt":
        user = os.environ.get("USERNAME", "")
        subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:F"],
                       capture_output=True, check=False)
    else:
        path.chmod(0o600)


class Remote:
    """SSH-сессия к серверу с выполнением команд от root (через sudo, если нужно)."""

    def __init__(self, server: Server, known_hosts: Path):
        import paramiko

        self.server = server
        self.client = paramiko.SSHClient()
        self.known_hosts = known_hosts
        self.host_key = None
        if known_hosts.exists():
            self.client.load_host_keys(str(known_hosts))
        remote = self

        class AskUser(paramiko.MissingHostKeyPolicy):
            def missing_host_key(self, client, hostname, key):
                ui.info(f"Отпечаток ключа сервера: {ui.bold(key_fingerprint(key))}")
                ui.info(ui.dim("Его можно сверить в панели хостинга или командой ssh-keygen -lf на сервере."))
                if not ui.confirm("Это ваш сервер, подключаемся?"):
                    raise ui.Abort("ключ сервера не подтверждён")
                remote.host_key = key

        self.client.set_missing_host_key_policy(AskUser())
        options = dict(hostname=server.host, port=server.port, username=server.user, timeout=20,
                       allow_agent=not server.password, look_for_keys=not (server.password or server.key_path))
        if server.password:
            options["password"] = server.password
        if server.key_path:
            options["key_filename"] = os.path.expanduser(server.key_path)
        try:
            self.client.connect(**options)
        except paramiko.PasswordRequiredException:
            options["passphrase"] = ui.secret("Пароль от SSH-ключа")
            self.client.connect(**options)
        transport = self.client.get_transport()
        self.host_key = self.host_key or transport.get_remote_server_key()
        self.root = self.exec("id -u", root=False)[1].strip() == "0"
        self.sudo_password = None
        if not self.root:
            code, _, _ = self.exec("sudo -n true", root=False)
            if code != 0:
                if not server.password:
                    server.password = ui.secret(f"Пароль sudo для {server.user}")
                self.sudo_password = server.password
                code, _, err = self.exec("true")
                if code != 0:
                    raise RuntimeError(f"Нет прав sudo у {server.user}: {err.strip()[-200:]}")

    def exec(self, command: str, *, root: bool = True, timeout: float = 900) -> tuple[int, str, str]:
        if root and not self.root:
            command = f"sudo -S -p '' bash -c {shlex.quote(command)}"
        elif root:
            command = f"bash -c {shlex.quote(command)}"
        stdin, stdout, stderr = self.client.exec_command(command, timeout=timeout)
        if root and not self.root and self.sudo_password is not None:
            stdin.write(self.sudo_password + "\n")
            stdin.flush()
        stdin.channel.shutdown_write()
        out = stdout.read().decode("utf-8", "replace")
        err = stderr.read().decode("utf-8", "replace")
        return stdout.channel.recv_exit_status(), out, err

    def must(self, command: str, what: str, timeout: float = 900) -> str:
        code, out, err = self.exec(command, timeout=timeout)
        if code != 0:
            raise RuntimeError(f"{what}: {(err or out).strip()[-600:]}")
        return out

    def write(self, path: str, content: str, mode: str = "644") -> None:
        data = base64.b64encode(content.encode()).decode()
        self.must(f"echo {data} | base64 -d > {shlex.quote(path)} && chmod {mode} {shlex.quote(path)}",
                  f"не удалось записать {path}")

    def close(self) -> None:
        self.client.close()


def resolve(domain: str) -> set[str]:
    try:
        return {info[4][0] for info in socket.getaddrinfo(domain, 443, socket.AF_INET)}
    except socket.gaierror:
        return set()


def server_ip(remote: Remote, host: str) -> str | None:
    try:
        ipaddress.ip_address(host)
        return host
    except ValueError:
        pass
    _, out, _ = remote.exec("curl -4 -fsS --max-time 10 https://api.ipify.org || "
                            "curl -4 -fsS --max-time 10 https://ifconfig.me", root=False)
    out = out.strip()
    return out if re.fullmatch(r"\d+\.\d+\.\d+\.\d+", out) else next(iter(resolve(host)), None)


def free_remote_port(remote: Remote) -> int:
    _, out, _ = remote.exec("ss -Htln | awk '{print $4}'", root=False)
    used = {int(m) for m in re.findall(r":(\d+)\s*$", out, re.M)}
    while True:
        port = random.randint(20000, 45000)
        if port not in used:
            return port


def provision(server: Server, domain: str, email: str, data_dir: Path, *, tls: bool = True) -> dict[str, str]:
    """Настраивает сервер и возвращает значения для .env. tls=False — только для тестов без домена."""
    tunnel_dir = data_dir / "tunnel"
    known_hosts = tunnel_dir / "known_hosts"
    tunnel_dir.mkdir(parents=True, exist_ok=True)
    ui.info(f"Подключаюсь к {server.user}@{server.host}:{server.port}…")
    remote = Remote(server, known_hosts)
    try:
        ui.ok("Подключено" + (" (root)" if remote.root else " (через sudo)"))
        release = remote.exec("cat /etc/os-release", root=False)[1]
        if not re.search(r"^ID(_LIKE)?=.*\b(debian|ubuntu)\b", release, re.M):
            raise RuntimeError("Поддерживаются серверы на Ubuntu или Debian")

        listeners = remote.must("ss -Htlnp '( sport = :80 or sport = :443 )' || true", "проверка портов")
        foreign = [line for line in listeners.splitlines() if line.strip() and "nginx" not in line]
        if foreign:
            raise RuntimeError("Порты 80/443 на сервере заняты не nginx — мастер не будет их трогать:\n"
                               + "\n".join(foreign[:4]))

        if tls:
            ip = server_ip(remote, server.host)
            while True:
                addresses = resolve(domain)
                if ip and ip in addresses:
                    ui.ok(f"Домен {domain} указывает на сервер ({ip})")
                    break
                ui.warn(f"Домен {domain} сейчас указывает на {', '.join(sorted(addresses)) or 'ничего'}, "
                        f"а сервер — {ip or 'адрес неизвестен'}.")
                ui.info(f"Создайте у регистратора домена A-запись: {domain} → {ip or 'IP сервера'}. "
                        "Обновление DNS занимает от минуты до часа.")
                if not ui.confirm("Проверить ещё раз?"):
                    raise ui.Abort("домен не указывает на сервер")

        ui.info("Устанавливаю nginx и certbot на сервере (до пары минут)…")
        packages = "nginx certbot python3-certbot-nginx" if tls else "nginx"
        remote.must(f"export DEBIAN_FRONTEND=noninteractive; apt-get update -qq && apt-get install -y -qq {packages}",
                    "установка nginx/certbot не удалась")
        ui.ok("nginx установлен")

        version = remote.exec("ssh -V 2>&1", root=False)[1]
        found = re.search(r"OpenSSH_(\d+)\.(\d+)", version)
        if found and (int(found[1]), int(found[2])) < (7, 8):
            raise RuntimeError(f"Нужен OpenSSH 7.8+ на сервере, сейчас {version.strip()}")

        config_path = f"/etc/nginx/sites-available/omnex-{domain}.conf"
        existing = remote.exec(f"cat {shlex.quote(config_path)}")[1]
        reuse = re.search(r"127\.0\.0\.1:(\d+)", existing)
        remote_port = int(reuse[1]) if reuse else free_remote_port(remote)

        public_key = generate_key(tunnel_dir, f"omnex@{socket.gethostname()}")
        line = authorized_keys_line(public_key, remote_port, domain)
        home = f"/home/{TUNNEL_USER}"
        remote.must(f"id -u {TUNNEL_USER} >/dev/null 2>&1 || useradd --system --create-home --home-dir {home} "
                    f"--shell /usr/sbin/nologin {TUNNEL_USER}", "не удалось создать пользователя туннеля")
        keys_file = f"{home}/.ssh/authorized_keys"
        current = remote.exec(f"cat {keys_file} 2>/dev/null")[1]
        kept = [entry for entry in current.splitlines() if entry.strip() and not entry.endswith(f" omnex:{domain}")]
        remote.must(f"mkdir -p {home}/.ssh && chmod 700 {home}/.ssh", "не удалось подготовить ~/.ssh")
        remote.write(keys_file, "\n".join([*kept, line]) + "\n", "600")
        remote.must(f"chown -R {TUNNEL_USER}: {home}/.ssh", "не удалось выставить владельца ~/.ssh")
        forwarding = remote.exec(f"sshd -T -C user={TUNNEL_USER},host=omnex,addr=127.0.0.1 2>/dev/null "
                                 "| grep -i '^allowtcpforwarding'")[1].strip().lower()
        if forwarding.endswith(" no") or forwarding.endswith(" local"):
            raise RuntimeError("На сервере запрещён проброс портов (AllowTcpForwarding). "
                               f"Разрешите его для пользователя {TUNNEL_USER} в /etc/ssh/sshd_config")
        ui.ok(f"Пользователь туннеля {TUNNEL_USER}: только порт 127.0.0.1:{remote_port}")

        ipv6 = remote.exec("test -f /proc/net/if_inet6", root=False)[0] == 0
        if not reuse or not tls:
            remote.write(config_path, nginx_config(domain, remote_port, ipv6))
        remote.must(f"ln -sf {config_path} /etc/nginx/sites-enabled/omnex-{domain}.conf && nginx -t && "
                    "systemctl reload nginx", "nginx не принял настройку")
        ui.ok("nginx настроен")

        if tls:
            ui.info("Получаю сертификат Let's Encrypt…")
            mail = f"-m {shlex.quote(email)}" if email else "--register-unsafely-without-email"
            remote.must(f"certbot --nginx -d {shlex.quote(domain)} --non-interactive --agree-tos {mail} "
                        "--redirect --keep-until-expiring", "certbot не выдал сертификат")
            ui.ok("HTTPS включён, сертификат будет продлеваться автоматически")

        known_hosts.write_text(known_hosts_line(server.host, server.port, remote.host_key), "ascii")
    finally:
        remote.close()
    url = f"{'https' if tls else 'http'}://{domain}"
    return {"EXPOSURE_MODE": "ssh-tunnel", "PUBLIC_URL": url, "TUNNEL_SSH_HOST": server.host,
            "TUNNEL_SSH_PORT": str(server.port), "TUNNEL_SSH_USER": TUNNEL_USER,
            "TUNNEL_REMOTE_PORT": str(remote_port)}
