"""Пароль (scrypt), TOTP (RFC 6238), подписанные cookie-токены и защита от перебора."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import struct
import time
from collections import deque

COOKIE_NAME = "cw_session"


# --- пароль ---
def hash_password(password: str) -> str:
    salt = os.urandom(16)
    n, r, p = 2**15, 8, 1
    h = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, maxmem=64 * 1024 * 1024, dklen=32)
    return f"scrypt${n}${r}${p}${salt.hex()}${h.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, h = stored.split("$")
        if algo != "scrypt":
            return False
        got = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p),
                             maxmem=64 * 1024 * 1024, dklen=len(bytes.fromhex(h)))
        return hmac.compare_digest(got, bytes.fromhex(h))
    except (ValueError, TypeError):
        return False


# --- TOTP ---
def new_totp_secret() -> str:
    return base64.b32encode(os.urandom(20)).decode().rstrip("=")


def _totp(secret: str, counter: int) -> str:
    key = base64.b32decode(secret.upper() + "=" * (-len(secret) % 8))
    mac = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    o = mac[-1] & 0x0F
    code = (struct.unpack(">I", mac[o:o + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{code:06d}"


class TotpVerifier:
    """Принимает код из соседних 30-секундных окон, но не даёт использовать один код дважды."""

    def __init__(self, secret: str):
        self.secret = secret
        self.last_counter = -1

    def verify(self, code: str) -> bool:
        code = "".join(ch for ch in code if ch.isdigit())
        if len(code) != 6:
            return False
        now = int(time.time() // 30)
        for c in (now - 1, now, now + 1):
            if c > self.last_counter and hmac.compare_digest(_totp(self.secret, c), code):
                self.last_counter = c
                return True
        return False


def totp_uri(secret: str, user: str, issuer: str = "Claude Web") -> str:
    from urllib.parse import quote
    return f"otpauth://totp/{quote(issuer)}:{quote(user)}?secret={secret}&issuer={quote(issuer)}"


# --- токены сессии ---
def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def make_token(key: bytes, user: str, ttl: float, *, mfa: bool = False, telegram_id: int | None = None) -> str:
    data = {"u": user, "exp": int(time.time() + ttl), "n": secrets.token_hex(4), "mfa": mfa}
    if telegram_id is not None:
        data["tg"] = telegram_id
    payload = _b64(json.dumps(data).encode())
    sig = _b64(hmac.new(key, payload.encode(), hashlib.sha256).digest())
    return f"{payload}.{sig}"


def check_token(key: bytes, token: str | None, user: str, *, require_mfa: bool = False,
                telegram_ids: frozenset[int] | None = None) -> bool:
    if not token or not token.isascii() or "." not in token:
        return False
    payload, sig = token.rsplit(".", 1)
    want = _b64(hmac.new(key, payload.encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(want, sig):
        return False
    try:
        data = json.loads(_unb64(payload))
    except ValueError:
        return False
    return (data.get("u") == user and data.get("exp", 0) > time.time()
            and (not require_mfa or data.get("mfa") is True)
            and (telegram_ids is None or data.get("tg") in telegram_ids))


# --- Telegram Mini App ---
def verify_telegram_init_data(init_data: str, bot_token: str, max_age: float = 86400) -> dict | None:
    """Проверяет подпись initData (core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app).
    Возвращает данные пользователя или None."""
    from urllib.parse import parse_qsl
    try:
        pairs = dict(parse_qsl(init_data, keep_blank_values=True, strict_parsing=True))
    except ValueError:
        return None
    got = pairs.pop("hash", "")  # поле signature (если есть) остаётся в строке проверки, как требует Telegram
    check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    want = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not got or not hmac.compare_digest(want, got):
        return None
    try:
        if time.time() - int(pairs.get("auth_date", "0")) > max_age:
            return None
        return json.loads(pairs.get("user", "null"))
    except ValueError:
        return None


# --- защита от перебора ---
class LoginLimiter:
    """Не больше 5 неудачных попыток с одного IP за 15 минут и 20 в сумме за час."""

    def __init__(self, per_ip: int = 5, ip_window: float = 900, total: int = 20, total_window: float = 3600):
        self.per_ip, self.ip_window = per_ip, ip_window
        self.total, self.total_window = total, total_window
        self.fails: dict[str, deque[float]] = {}
        self.all: deque[float] = deque()

    def _trim(self, q: deque[float], window: float) -> None:
        cutoff = time.monotonic() - window
        while q and q[0] < cutoff:
            q.popleft()

    def blocked(self, ip: str) -> bool:
        q = self.fails.get(ip, deque())
        self._trim(q, self.ip_window)
        self._trim(self.all, self.total_window)
        return len(q) >= self.per_ip or len(self.all) >= self.total

    def fail(self, ip: str) -> None:
        now = time.monotonic()
        self.fails.setdefault(ip, deque()).append(now)
        self.all.append(now)

    def success(self, ip: str) -> None:
        self.fails.pop(ip, None)
