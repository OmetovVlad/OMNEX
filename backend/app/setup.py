"""Первичная настройка входа: логин, пароль, 2FA. Пишет значения в backend/.env.

    python -m app.setup              — спросит логин и пароль
    python -m app.setup --no-totp    — без 2FA (только для локальной проверки)

Полная настройка со всеми шагами — мастер установки: python -m app.wizard
"""

from __future__ import annotations

import argparse
import getpass
import os
import secrets

from .auth import hash_password, new_totp_secret, totp_uri
from .config import ENV_PATH, ROOT, load_environment


def update_env(values: dict[str, str]) -> None:
    lines = ENV_PATH.read_text("utf-8").splitlines() if ENV_PATH.exists() else \
        (ROOT / ".env.example").read_text("utf-8").splitlines()
    seen = set()
    for i, line in enumerate(lines):
        key = line.split("=", 1)[0].strip()
        if key in values and not line.lstrip().startswith("#"):
            lines[i] = f"{key}={values[key]}"
            seen.add(key)
    lines += [f"{k}={v}" for k, v in values.items() if k not in seen]
    ENV_PATH.write_text("\n".join(lines) + "\n", "utf-8")
    if os.name != "nt":
        ENV_PATH.chmod(0o600)  # в .env пароль, ключи и токен бота


def login_values(user: str, password: str, totp: bool) -> tuple[dict[str, str], str | None]:
    """Значения .env для входа и секрет TOTP (None — без 2FA)."""
    values = {"AUTH_USER": user, "AUTH_PASSWORD_HASH": hash_password(password)}
    if not os.getenv("SECRET_KEY"):
        values["SECRET_KEY"] = secrets.token_urlsafe(48)
    secret = new_totp_secret() if totp else None
    values["TOTP_SECRET"] = secret or ""
    return values, secret


def print_totp(secret: str, user: str) -> None:
    uri = totp_uri(secret, user, issuer="OMNEX")
    print("\nДобавьте аккаунт в приложение-аутентификатор (Google Authenticator, Aegis, 1Password…):\n")
    try:
        import qrcode
        qr = qrcode.QRCode(border=1)
        qr.add_data(uri)
        qr.print_ascii(invert=True)
    except ImportError:
        pass
    print(f"Или вручную, ключ: {secret}\n")


def main() -> None:
    load_environment()
    ap = argparse.ArgumentParser()
    ap.add_argument("--user")
    ap.add_argument("--password", help="лучше не указывать: спросит без отображения")
    ap.add_argument("--no-totp", action="store_true")
    args = ap.parse_args()

    user = args.user or input("Логин: ").strip()
    password = args.password or getpass.getpass("Пароль (от 12 символов): ")
    if not args.password:
        if getpass.getpass("Повторите пароль: ") != password:
            raise SystemExit("Пароли не совпадают")
    if len(password) < 12 and not args.password:
        raise SystemExit("Слишком короткий пароль")

    values, secret = login_values(user, password, not args.no_totp)
    if secret:
        print_totp(secret, user)
    update_env(values)
    print(f"Готово, записано в {ENV_PATH}")
    print("Папки проектов задаются в PROJECT_ROOTS (по умолчанию ~/Projects). "
          "После запуска откройте http://127.0.0.1:8787")


if __name__ == "__main__":
    main()
