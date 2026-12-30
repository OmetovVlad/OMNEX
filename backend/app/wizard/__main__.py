"""Мастер установки OMNEX: отвечаете на вопросы — всё устанавливается и настраивается.

    python -m app.wizard                 — полная установка или перенастройка
    python -m app.wizard --only publish  — только отдельные шаги (через запятую):
        build, browser, cli, login, projects, publish, telegram, start
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

if sys.version_info < (3, 12):
    raise SystemExit("Нужен Python 3.12 или новее")

from dotenv import dotenv_values  # noqa: E402

from app.auth import TotpVerifier, new_totp_secret  # noqa: E402
from app.config import ENV_PATH, ROOT, load_environment, norm_path, path_in_roots  # noqa: E402
from app.setup import login_values, print_totp, update_env  # noqa: E402

from . import autostart, cloudflare, system, telegram, ui, vps  # noqa: E402

STEPS = ["build", "browser", "cli", "login", "projects", "publish", "telegram", "start"]
NAMES = {"build": "Интерфейс", "browser": "Браузер для агентов", "cli": "Claude Code и Codex",
         "login": "Вход в OMNEX", "projects": "Доступ к файлам", "publish": "Доступ из интернета",
         "telegram": "Telegram", "start": "Запуск"}
HTTPS_MODES = ("ssh-tunnel", "cloudflare", "quick-tunnel")


class Wizard:
    def __init__(self, test_no_tls: bool = False):
        load_environment()
        self.test_no_tls = test_no_tls
        self.public_url_before = self.env().get("PUBLIC_URL") or ""

    @staticmethod
    def env() -> dict[str, str]:
        return {k: v or "" for k, v in dotenv_values(ENV_PATH).items()} if ENV_PATH.exists() else {}

    def save(self, values: dict[str, str]) -> None:
        update_env(values)
        os.environ.update(values)

    @property
    def port(self) -> int:
        return int(self.env().get("PORT") or 8787)

    def local_origins(self) -> list[str]:
        return [f"http://127.0.0.1:{self.port}", f"http://localhost:{self.port}"]

    # --- шаги ---

    def build(self) -> None:
        system.build_frontend()

    def browser(self) -> None:
        system.install_browser()

    def cli(self) -> None:
        choice = ui.choose("С какими агентами будете работать?", [
            ("both", "Claude Code и Codex", ""),
            ("claude", "Только Claude Code", "нужна подписка Claude Pro/Max или ключ API"),
            ("codex", "Только Codex", "нужна подписка ChatGPT или ключ OpenAI"),
            ("skip", "Пропустить", "настроить позже"),
        ], default="both")
        engines = {"both": ["claude", "codex"], "claude": ["claude"], "codex": ["codex"]}.get(choice, [])
        for engine in engines:
            name = "Claude Code" if engine == "claude" else "Codex"
            path = system.cli_path(engine)
            if path:
                ui.ok(f"{name} уже установлен: {path}")
            elif not ui.confirm(f"Установить {name}?") or not system.install_cli(engine):
                continue
            done, email = system.logged_in(engine)
            if done:
                ui.ok(f"{name}: вход выполнен{': ' + email if email else ''}")
            elif ui.confirm(f"Войти в аккаунт {name} сейчас?"):
                system.login(engine)

    def login(self) -> None:
        current = self.env()
        if current.get("AUTH_PASSWORD_HASH") and not ui.confirm(
                f"Вход уже настроен (логин {current.get('AUTH_USER')}). Сменить логин и пароль?", default=False):
            if not current.get("TOTP_SECRET") and ui.confirm("Двухфакторная защита выключена. Включить?"):
                self.enable_totp(current.get("AUTH_USER") or "")
            return
        user = ui.ask("Логин для входа в OMNEX", getpass.getuser())
        while True:
            password = ui.secret("Пароль (от 12 символов)")
            if len(password) < 12:
                ui.warn("Слишком короткий пароль.")
            elif ui.secret("Повторите пароль") != password:
                ui.warn("Пароли не совпадают.")
            else:
                break
        values, _ = login_values(user, password, totp=False)
        self.save(values)
        ui.ok("Логин и пароль сохранены")
        ui.info("Двухфакторная защита: при входе с пароля нужен ещё код из приложения на телефоне.")
        ui.info(ui.dim("Обязательна для веб-терминала; при доступе из интернета очень рекомендуется."))
        if ui.confirm("Включить двухфакторную защиту?"):
            self.enable_totp(user)

    def enable_totp(self, user: str) -> None:
        secret = new_totp_secret()
        print_totp(secret, user)
        checker = TotpVerifier(secret)
        for _ in range(5):
            code = ui.ask("Введите 6-значный код из приложения (пусто — отменить 2FA)", allow_empty=True)
            if not code:
                ui.warn("2FA не включена.")
                return
            if checker.verify(code):
                self.save({"TOTP_SECRET": secret})
                ui.ok("Двухфакторная защита включена")
                return
            ui.warn("Код не подошёл. Проверьте время на телефоне и попробуйте ещё раз.")
        ui.warn("2FA не включена.")

    def projects(self) -> None:
        from app.accounts import CONFIGURED_DIR, HOME_VAR

        current = self.env().get("PROJECT_ROOTS") or os.getenv("PROJECT_ROOTS") or ""
        entries = [path.strip() for path in current.split(",") if path.strip()]
        roots = tuple(os.path.expanduser(path) for path in entries if path != "*")
        mode = ui.choose("К каким файлам дать доступ OMNEX?", [
            ("all", "Весь компьютер", "Все диски и папки, доступные вашей учётной записи."),
            ("projects", "Только выбранные папки", "Проекты и файлы в папках, которые вы укажете."),
        ], default="all" if not entries or "*" in entries else "projects")
        selected = ", ".join(("*", *roots)) if mode == "all" else self.project_folders(roots)
        self.save({"PROJECT_ROOTS": selected, **{HOME_VAR[e]: str(p) for e, p in CONFIGURED_DIR.items()}})
        ui.ok("Доступ к файлам настроен")

    def project_folders(self, roots: tuple[str, ...]) -> str:
        from app import codex_history, sessinfo
        from app.accounts import SYSTEM_DIR

        roots = roots or (str(Path.home() / "Projects"),)
        data_dir = ROOT / (os.getenv("DATA_DIR") or "data")
        found = [s.cwd for s in sessinfo.list_sessions() if s.cwd]
        found.extend(s.cwd for s in codex_history.scan(SYSTEM_DIR["codex"]))
        detected = {}
        for cwd in found:
            path = Path(cwd)
            if (path.is_absolute() and path.is_dir() and path.parent != path and norm_path(cwd) != norm_path(str(Path.home()))
                    and "," not in cwd and not path_in_roots(cwd, (*roots, str(data_dir)))
                    and not sessinfo.is_internal_workspace(cwd, data_dir)):
                detected.setdefault(norm_path(cwd), cwd)

        ui.info("Агенты работают только в разрешённых папках. Несколько папок — через запятую.")
        if detected:
            ui.info("К списку предложенных папок добавлены проекты из локальных чатов Claude Code и Codex.")
        selected = ui.ask("Папки с проектами", ", ".join((*roots, *detected.values())))
        for root in selected.split(","):
            root = root.strip()
            if root and root != "*":
                path = Path(os.path.expanduser(root))
                if not path.exists() and ui.confirm(f"Папки {path} нет. Создать?"):
                    path.mkdir(parents=True, exist_ok=True)
        return selected

    def publish(self) -> None:
        current = self.env().get("EXPOSURE_MODE") or "local"
        mode = ui.choose("Как открывать OMNEX?", [
            ("local", "Только на этом компьютере", f"http://127.0.0.1:{self.port}, без доступа из интернета"),
            ("vps", "Свой домен через свой VPS", "нужны сервер на Ubuntu/Debian с SSH-доступом и домен"),
            ("cloudflare", "Свой домен через Cloudflare", "нужен домен, подключённый к Cloudflare (бесплатный тариф)"),
            ("quick", "Временный адрес Cloudflare", "без домена; адрес меняется при каждом перезапуске"),
        ], default={"ssh-tunnel": "vps", "cloudflare": "cloudflare", "quick-tunnel": "quick"}.get(current, "local"))
        if mode == "local":
            self.save({"EXPOSURE_MODE": "local", "PUBLIC_URL": "", "COOKIE_SECURE": "false",
                       "ALLOWED_ORIGINS": ",".join([*self.local_origins(), "http://localhost:5173"])})
            ui.ok(f"OMNEX будет доступен на http://127.0.0.1:{self.port}")
            return
        if mode == "vps":
            values = self.publish_vps()
        elif mode == "cloudflare":
            domain = self.ask_domain()
            values = cloudflare.named_tunnel(domain, self.port, ROOT_DATA)
        else:
            values = cloudflare.quick_tunnel()
        origins = [values["PUBLIC_URL"]] if values.get("PUBLIC_URL") else []
        self.save({**values, "COOKIE_SECURE": "true", "ALLOWED_ORIGINS": ",".join([*origins, *self.local_origins()])})
        ui.ok(f"Адрес: {values.get('PUBLIC_URL') or 'выдаст Cloudflare при запуске'}")
        if not self.env().get("TOTP_SECRET"):
            ui.warn("OMNEX будет открыт из интернета, а двухфакторная защита выключена.")
            if ui.confirm("Включить её сейчас?"):
                self.enable_totp(self.env().get("AUTH_USER") or "")

    def ask_domain(self) -> str:
        # Прежний домен — по умолчанию (временный адрес trycloudflare своим доменом не считается).
        previous = (urlsplit(self.env().get("PUBLIC_URL") or "").hostname or "").lower()
        if previous.endswith(".trycloudflare.com") or vps.valid_domain(previous):
            previous = ""
        return ui.ask("Домен или поддомен для OMNEX (например, omnex.example.com)", previous or None,
                      validate=vps.valid_domain).lower()

    def publish_vps(self) -> dict[str, str]:
        current = self.env()
        domain = self.ask_domain()
        host = ui.ask("IP-адрес или имя сервера", current.get("TUNNEL_SSH_HOST") or None)
        port = int(ui.ask("SSH-порт", current.get("TUNNEL_SSH_PORT") or "22",
                          validate=lambda v: None if v.isdigit() and 0 < int(v) < 65536 else "Номер порта 1–65535"))
        user = ui.ask("Пользователь SSH (root или с правами sudo)", "root")
        how = ui.choose("Как входить на сервер?", [
            ("password", "Пароль", "используется только сейчас и не сохраняется"),
            ("key", "SSH-ключ", "файл ключа, например ~/.ssh/id_ed25519"),
        ], default="password")
        server = vps.Server(host, port, user)
        if how == "password":
            server.password = ui.secret(f"Пароль {user}@{host}")
        else:
            server.key_path = ui.ask("Путь к ключу", str(Path.home() / ".ssh" / "id_ed25519"))
        email = "" if self.test_no_tls else ui.ask(
            "E-mail для уведомлений Let's Encrypt о сертификате (можно пусто)", "", allow_empty=True)
        return vps.provision(server, domain, email, ROOT_DATA, tls=not self.test_no_tls)

    def telegram(self) -> None:
        current = self.env()
        if current.get("EXPOSURE_MODE") not in HTTPS_MODES:
            ui.info("Telegram Mini App работает только по HTTPS — сначала включите доступ из интернета.")
            return
        if not ui.confirm("Подключить Telegram-бота для входа в OMNEX из Telegram?"):
            return
        token = current.get("TELEGRAM_BOT_TOKEN") or ""
        if token and not ui.confirm(f"Оставить текущего бота (токен …{token[-6:]})?"):
            token = ""
        if not token:
            ui.info("Создайте бота: откройте @BotFather в Telegram → /newbot → придумайте имя → скопируйте токен.")
        while True:
            token = token or ui.secret("Токен бота")
            if problem := telegram.valid_token(token):
                ui.warn(problem)
                token = ""
                continue
            try:
                bot = telegram.api(token, "getMe")
                break
            except telegram.TelegramError as exc:
                ui.warn(f"Токен не подошёл: {exc}")
                token = ""
        ui.ok(f"Бот @{bot['username']}")
        ids = [int(x) for x in (current.get("TELEGRAM_ALLOWED_IDS") or "").split(",") if x.strip().isdigit()]
        if ids and ui.confirm(f"Доступ уже есть у ID {', '.join(map(str, ids))}. Оставить их?"):
            pass
        else:
            ids = []
        while not ids or ui.confirm("Добавить ещё одного пользователя Telegram?", default=False):
            user = None
            if ui.confirm("Определить ID автоматически (нужно нажать /start у бота)?"):
                user = telegram.wait_for_start(token, bot)
                if user and not ui.confirm(f"Это вы: {telegram.describe(user)}?"):
                    user = None
            if user:
                ids.append(user["id"])
            else:
                value = ui.ask("ID пользователя Telegram (числом; узнать можно у @userinfobot)",
                               validate=lambda v: None if v.isdigit() else "ID — это число")
                ids.append(int(value))
            ids = list(dict.fromkeys(ids))
            ui.ok(f"Доступ из Telegram: {', '.join(map(str, ids))}")
        self.save({"TELEGRAM_BOT_TOKEN": token, "TELEGRAM_ALLOWED_IDS": ",".join(map(str, ids))})
        if ui.confirm("Разрешить веб-терминал (команды на этом компьютере из браузера/Telegram)?", default=False):
            self.save({"WEBAPP_TERMINAL_ENABLED": "true"})
            if not self.env().get("TOTP_SECRET"):
                ui.warn("Терминал откроется только после включения двухфакторной защиты.")

    def start(self) -> None:
        stopped = autostart_stop()
        if stopped:
            ui.info("Перезапускаю OMNEX с новыми настройками…")
        if ui.confirm("Запускать OMNEX автоматически при входе в систему?"):
            autostart.install()
        else:
            autostart.start()
        local = f"http://127.0.0.1:{self.port}"
        if autostart.wait_healthy(local):
            ui.ok(f"OMNEX работает: {local}")
        else:
            ui.error("OMNEX не ответил за 90 секунд. Подробности: backend/backend.log и backend/supervisor.log")
            return
        env = self.env()
        mode = env.get("EXPOSURE_MODE")
        if mode not in HTTPS_MODES:
            return
        url = env.get("PUBLIC_URL") or ""
        if mode == "quick-tunnel":
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline and (not url or url == self.public_url_before):
                time.sleep(2)
                url = self.env().get("PUBLIC_URL") or ""
        if url and autostart.wait_healthy(url, timeout=120):
            ui.ok(f"Доступ из интернета: {url}")
            if mode == "quick-tunnel" and env.get("TELEGRAM_BOT_TOKEN"):
                ui.info("Кнопка «OMNEX» в Telegram обновляется автоматически с новым адресом.")
        else:
            ui.warn(f"Адрес {url or '(ещё не выдан)'} пока не отвечает — туннелю может понадобиться минута. "
                    "Подробности: backend/supervisor.log")
        env = self.env()
        if url and mode != "quick-tunnel" and env.get("TELEGRAM_BOT_TOKEN"):
            ids = [int(x) for x in env.get("TELEGRAM_ALLOWED_IDS", "").split(",") if x.strip().isdigit()]
            try:
                telegram.setup_menu(env["TELEGRAM_BOT_TOKEN"], url, ids)
                ui.ok("Кнопка OMNEX добавлена в меню бота")
            except telegram.TelegramError as exc:
                ui.warn(f"Не удалось настроить кнопку бота: {exc}")


def autostart_stop() -> bool:
    """Останавливает уже работающий супервизор этой копии OMNEX (вместе с бэкендом и туннелем)."""
    import psutil

    from app.accounts import kill_process

    target = str(autostart.SUPERVISOR)
    found = False
    for process in psutil.process_iter(["pid", "cmdline"]):
        cmdline = process.info.get("cmdline") or []
        if any(Path(part).name == "supervisor.py" and os.path.normcase(str(Path(part).resolve())) ==
               os.path.normcase(target) for part in cmdline if part.endswith("supervisor.py")):
            kill_process(process.info["pid"])
            found = True
    if found:
        time.sleep(2)
    return found


ROOT_DATA = Path(os.getenv("DATA_DIR") or "data")
if not ROOT_DATA.is_absolute():
    ROOT_DATA = system.BACKEND / ROOT_DATA


def main() -> None:
    parser = argparse.ArgumentParser(description="Мастер установки OMNEX")
    parser.add_argument("--only", help="шаги через запятую: " + ", ".join(STEPS))
    parser.add_argument("--test-no-tls", action="store_true", help=argparse.SUPPRESS)  # проверка VPS без домена
    args = parser.parse_args()
    steps = [s.strip() for s in args.only.split(",")] if args.only else STEPS
    unknown = [s for s in steps if s not in STEPS]
    if unknown:
        raise SystemExit(f"Неизвестные шаги: {', '.join(unknown)}. Есть: {', '.join(STEPS)}")
    os.chdir(system.BACKEND)
    sys.stdout.reconfigure(line_buffering=True)  # вывод мастера и запущенных команд — в правильном порядке
    ui.title("Установка OMNEX")
    ui.info("Отвечайте на вопросы; в скобках — ответ по умолчанию, его можно принять клавишей Enter.")
    wizard = Wizard(test_no_tls=args.test_no_tls)
    try:
        for number, step in enumerate(steps, 1):
            ui.step(number, len(steps), NAMES[step])
            while True:
                try:
                    getattr(wizard, step)()
                    break
                except (RuntimeError, OSError) as exc:
                    ui.error(str(exc))
                    if not ui.confirm("Попробовать этот шаг ещё раз?"):
                        ui.warn("Шаг пропущен. Повторить его можно командой: "
                                f"python -m app.wizard --only {step}")
                        break
    except ui.Abort as exc:
        print()
        ui.warn(f"Установка остановлена ({exc}). Запустите её снова — уже сделанное повторно не потребуется.")
        sys.exit(1)
    ui.title("Готово")
    env = wizard.env()
    ui.info(f"На этом компьютере: http://127.0.0.1:{wizard.port}")
    if env.get("PUBLIC_URL"):
        ui.info(f"Из интернета:       {env['PUBLIC_URL']}")
    ui.info(f"Логин:              {env.get('AUTH_USER')}" + (" + код 2FA" if env.get("TOTP_SECRET") else ""))
    ui.info("Перенастроить:      запустите установку ещё раз")


if __name__ == "__main__":
    main()
