import asyncio
from collections.abc import Callable
from dataclasses import dataclass

from app.accounts import Accounts
from app.codex import SubscriptionLimits
from app.core.exceptions import Conflict, InvalidInput, StorageFailure
from app.entities.account import Account
from app.limit_resets import LimitResets, ResetError


@dataclass(frozen=True)
class LimitService:
    accounts: Accounts
    codex: SubscriptionLimits
    claude: LimitResets
    cleared: Callable
    publish: Callable[[dict], None]

    def _select(self, engine: str, account_id: str | None) -> Account:
        try:
            if account_id:
                return self.accounts.require(account_id, engine)
            return self.accounts.for_engine(engine)
        except ValueError as exc:
            raise InvalidInput(str(exc)) from None

    async def codex_limits(self, account_id: str | None) -> dict | None:
        try:
            selected = self._select("codex", account_id)
            await asyncio.to_thread(self.accounts.prepare, selected)
            return await self.codex.get(selected)
        except ValueError as exc:
            raise InvalidInput(str(exc)) from None
        except OSError:
            raise StorageFailure("Не удалось прочитать настройки аккаунта") from None

    async def resets(self, account_id: str | None) -> dict | None:
        return await self.claude.get(self._select("claude", account_id))

    async def use_reset(self, account_id: str | None, grant: str) -> str:
        selected = self._select("claude", account_id)
        try:
            done = await self.claude.use(selected, grant)
            self.cleared(selected.id, done["cleared"], done["weeklyResetsAt"])
            return done["message"]
        except ResetError as exc:
            raise Conflict(str(exc)) from None
        finally:
            self.publish(
                {"type": "limit_resets", "id": selected.id, "resets": await self.claude.get(selected)}
            )
