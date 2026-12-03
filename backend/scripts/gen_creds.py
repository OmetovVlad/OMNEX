"""Генерирует надёжный пароль и 2FA, пишет в .env и печатает данные для входа.

    python scripts/gen_creds.py <логин>
"""
import secrets
import string
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.auth import hash_password, new_totp_secret, totp_uri  # noqa: E402
from app.setup import update_env  # noqa: E402

user = sys.argv[1]
alphabet = string.ascii_letters + string.digits
password = "-".join("".join(secrets.choice(alphabet) for _ in range(6)) for _ in range(4))
totp = new_totp_secret()
update_env({
    "AUTH_USER": user,
    "AUTH_PASSWORD_HASH": hash_password(password),
    "TOTP_SECRET": totp,
    "SECRET_KEY": secrets.token_urlsafe(48),
})
print(f"USER={user}\nPASSWORD={password}\nTOTP={totp}\nURI={totp_uri(totp, user)}")
