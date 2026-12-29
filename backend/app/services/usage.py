import logging
import time
from collections.abc import Callable
from dataclasses import dataclass

from app.repositories.limits import LimitRepository

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ClaudeUsage:
    repository: LimitRepository
    publish: Callable[[dict], None]
    changed: Callable[[str], None]

    def update_limits(self, pid: str, raw: dict) -> None:
        """Лимиты подписки (5-часовое окно и неделя) — приходят от CLI после каждого запроса."""
        windows = raw.get("unifiedWindows") or {}
        if not windows and raw.get("rateLimitType"):
            windows = {
                raw["rateLimitType"]: {
                    "utilization": raw.get("utilization"),
                    "resetsAt": raw.get("resetsAt"),
                    "status": raw.get("status"),
                }
            }
        if not windows:
            return
        prev = (self.repository.data.get(pid) or {}).get("windows", {})
        self._save_limits(
            pid,
            {
                "windows": {**prev, **windows},
                "updated": time.time(),
                "overage": raw.get("overageStatus"),
                "status": raw.get("status"),
            },
        )

    def limits_cleared(self, pid: str, cleared: list[str], weekly_resets_at: float | None) -> None:
        """После сброса лимитов: обнуляет шкалы сразу, не дожидаясь следующего ответа CLI."""
        limits = self.repository.data.get(pid)
        if not limits:
            return
        windows = dict(limits.get("windows") or {})
        for key in cleared:
            if key in windows:
                # Неделя продолжается по прежнему расписанию, 5-часовое окно начнётся со следующего запроса.
                resets_at = (weekly_resets_at or windows[key].get("resetsAt")) if key != "five_hour" else None
                windows[key] = {"utilization": 0, "resetsAt": resets_at, "status": "allowed"}
        self._save_limits(pid, {**limits, "windows": windows, "updated": time.time(), "status": "allowed"})

    def _save_limits(self, pid: str, limits: dict) -> None:
        try:
            self.repository.store(pid, limits)
        except OSError:
            log.warning("Cannot persist subscription usage", exc_info=True)
        self.publish({"type": "limits", "engine": "claude", "id": pid, "limits": limits})
        self.changed(pid)
