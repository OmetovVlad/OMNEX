"""Login decisions. The HTTP transport handles cookies, client IP and authorization headers."""

import asyncio
import logging
from dataclasses import dataclass

from app import auth
from app.core.config import Config
from app.core.exceptions import AccessDenied, NotFound, RateLimited, Unauthorized

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class AuthService:
    cfg: Config
    limiter: auth.LoginLimiter
    totp: auth.TotpVerifier | None

    def _check_limit(self, ip: str) -> None:
        if self.limiter.blocked(ip):
            raise RateLimited("Слишком много попыток, попробуйте позже")

    async def login(self, ip: str, username: str, password: str, code: str) -> tuple[str, int]:
        self._check_limit(ip)
        user_ok = username.strip() == self.cfg.auth_user
        pass_ok = await asyncio.to_thread(auth.verify_password, password, self.cfg.auth_password_hash)
        code_ok = self.totp.verify(code) if self.totp and user_ok and pass_ok else self.totp is None
        if not (user_ok and pass_ok and code_ok):
            self.limiter.fail(ip)
            log.warning("Неудачный вход с %s", ip)
            await asyncio.sleep(1)
            raise Unauthorized("Неверный логин, пароль или код")
        self.limiter.success(ip)
        ttl = self.cfg.session_days * 86400
        token = auth.make_token(self.cfg.secret_key, self.cfg.auth_user, ttl, mfa=self.totp is not None)
        log.info("Вход с %s", ip)
        return token, int(ttl)

    def telegram(self, ip: str, init_data: str) -> str:
        if not (self.cfg.tg_bot_token and self.cfg.tg_allowed_ids):
            raise NotFound("Вход через Telegram не настроен")
        self._check_limit(ip)
        user = auth.verify_telegram_init_data(init_data, self.cfg.tg_bot_token)
        if not user or user.get("id") not in self.cfg.tg_allowed_ids:
            self.limiter.fail(ip)
            log.warning("Отказ во входе через Telegram с %s (id=%s)", ip, (user or {}).get("id"))
            raise AccessDenied("Этот Telegram-аккаунт не допущен")
        self.limiter.success(ip)
        log.info("Вход через Telegram: id=%s", user.get("id"))
        return auth.make_token(self.cfg.secret_key, self.cfg.auth_user, 86400, telegram_id=user["id"])
