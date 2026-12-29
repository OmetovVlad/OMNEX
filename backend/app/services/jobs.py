import asyncio
from dataclasses import dataclass

from app.accounts import Accounts
from app.core.exceptions import InvalidInput, NotFound
from app.webapp_tasks import WebAppTasks


@dataclass(frozen=True)
class JobService:
    accounts: Accounts
    schedulers: dict[str, WebAppTasks]

    def _check_account(self, account: str | None, engine: str) -> None:
        if account:
            self.accounts.require(account, engine)
        elif engine == "api":
            self.accounts.for_engine("api")

    async def list_jobs(self, engine: str) -> dict:
        return await asyncio.to_thread(self.schedulers[engine].list)

    def create(self, engine: str, data: dict) -> str:
        try:
            self._check_account(data.get("account"), engine)
            return self.schedulers[engine].create(data)
        except (ValueError, RuntimeError) as exc:
            raise InvalidInput(str(exc)) from None

    def update(self, engine: str, job_id: str, data: dict) -> None:
        try:
            self._check_account(data.get("account"), engine)
            self.schedulers[engine].update(job_id, data)
        except KeyError:
            raise NotFound("Задание не найдено") from None
        except (ValueError, RuntimeError) as exc:
            raise InvalidInput(str(exc)) from None

    def delete(self, engine: str, job_id: str) -> None:
        try:
            self.schedulers[engine].delete(job_id)
        except KeyError:
            raise NotFound("Задание не найдено") from None
        except ValueError as exc:
            raise InvalidInput(str(exc)) from None

    async def run(self, engine: str, job_id: str) -> str:
        try:
            return await self.schedulers[engine].run(job_id)
        except KeyError:
            raise NotFound("Задание не найдено") from None
        except ValueError as exc:
            raise InvalidInput(str(exc)) from None
