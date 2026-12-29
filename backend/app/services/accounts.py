from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from app.accounts import Accounts, LoginJob
from app.core.exceptions import InvalidInput, NotFound, StorageFailure


@dataclass(frozen=True)
class AccountService:
    accounts: Accounts
    publish: Callable[[dict], None]
    changed: Callable[[], None]
    delete: Callable[[str], Awaitable[None]]

    def login_job(self, account_id: str) -> LoginJob:
        job = self.accounts.jobs.get(account_id)
        if not job:
            raise NotFound("Вход для аккаунта не запущен")
        return job

    async def accounts_list(self) -> dict:
        await self.accounts.statuses()
        return self.accounts.public()

    async def accounts_create(self, engine: str, name: str, local: bool) -> dict:
        try:
            if engine == "codex" and local and not self.accounts.local_login_available():
                raise ValueError("Уже выполняется вход Codex через браузер. Завершите или отмените его.")
            account = self.accounts.create(engine, name)
            job = self.accounts.login(account, local, self.publish, self.changed)
            self.changed()
            return job.public()
        except ValueError as exc:
            raise InvalidInput(str(exc)) from None
        except OSError:
            raise StorageFailure("Не удалось создать папку аккаунта") from None

    async def accounts_create_api(self, name: str, base_url: str, token: str) -> dict:
        try:
            await self.accounts.create_api(name, base_url, token)
        except ValueError as exc:
            raise InvalidInput(str(exc)) from None
        self.changed()
        return self.accounts.public()

    async def accounts_refresh_api(self, account_id: str) -> dict:
        """Перечитать список моделей API-провайдера."""
        try:
            await self.accounts.refresh_api(account_id)
        except ValueError as exc:
            raise InvalidInput(str(exc)) from None
        self.changed()
        return self.accounts.public()

    async def accounts_set_manual_model(self, account_id: str, model_id: str, enabled: bool) -> dict:
        try:
            self.accounts.set_api_model(account_id, model_id, enabled)
        except ValueError as exc:
            raise InvalidInput(str(exc)) from None
        except OSError:
            raise StorageFailure("Не удалось сохранить модель") from None
        self.changed()
        return self.accounts.public()

    async def accounts_set_manual_only(self, account_id: str, enabled: bool) -> dict:
        try:
            self.accounts.set_api_manual_only(account_id, enabled)
        except ValueError as exc:
            raise InvalidInput(str(exc)) from None
        except OSError:
            raise StorageFailure("Не удалось сохранить настройку") from None
        self.changed()
        return self.accounts.public()

    async def account_default(self, engine: str, account_id: str) -> dict:
        try:
            self.accounts.set_default(engine, account_id)
            self.changed()
            return self.accounts.public()
        except ValueError as exc:
            raise InvalidInput(str(exc)) from None

    async def account_login_status(self, account_id: str) -> dict:
        return self.login_job(account_id).public()

    async def account_login_code(self, account_id: str, code: str) -> dict:
        job = self.login_job(account_id)
        try:
            await job.submit(code)
        except ValueError as exc:
            raise InvalidInput(str(exc)) from None
        return job.public()

    async def account_login_cancel(self, account_id: str) -> dict:
        job = self.login_job(account_id)
        await job.cancel()
        return job.public()

    async def account_relogin(self, account_id: str, local: bool) -> dict:
        try:
            account = self.accounts.require(account_id)
            return self.accounts.login(account, local, self.publish, self.changed).public()
        except ValueError as exc:
            raise InvalidInput(str(exc)) from None

    async def account_rename(self, account_id: str, name: str) -> dict:
        try:
            self.accounts.rename(account_id, name)
            self.changed()
            return self.accounts.public()
        except ValueError as exc:
            raise InvalidInput(str(exc)) from None

    async def account_delete(self, account_id: str) -> dict:
        try:
            await self.delete(account_id)
            return self.accounts.public()
        except ValueError as exc:
            raise InvalidInput(str(exc)) from None
        except (OSError, TimeoutError):
            raise StorageFailure("Не удалось удалить аккаунт. Повторите попытку.") from None
