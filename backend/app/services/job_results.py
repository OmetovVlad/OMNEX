from __future__ import annotations

import time

from app.browser import BrowserError
from app.webapp_tasks import RETRY_REASONS, RETRY_SCOPES


def report_job_result(jobs, sid, command):
    tasks = next((t for t in jobs.values() if t.owns(sid)), None)
    if tasks is None:
        raise BrowserError("not_a_job", "report_result доступен только запускам заданий WebApp")
    outcome, summary = command.get("outcome"), command.get("summary")
    if (
        outcome not in ("completed", "partial", "blocked", "error")
        or not isinstance(summary, str)
        or not summary.strip()
    ):
        raise BrowserError(
            "invalid_result", "Нужны outcome completed/partial/blocked/error и непустой summary"
        )
    retryable = command.get("retryable", False)
    reason, scope = command.get("retry_reason"), command.get("retry_scope")
    if (
        type(retryable) is not bool
        or (retryable and (outcome == "completed" or reason not in RETRY_REASONS))
        or (scope is not None and scope not in RETRY_SCOPES)
    ):
        raise BrowserError(
            "invalid_result", "Для автоповтора нужна временная причина и допустимый retry_scope"
        )
    result = {"outcome": outcome, "summary": summary[:4000], "at": time.time()}
    if "retryable" in command:
        result.update(retryable=retryable, retry_reason=reason if retryable else None, retry_scope=scope)
    try:
        tasks.record_result(sid, result)
    except ValueError as exc:
        raise BrowserError("result_frozen", str(exc)) from None
    return {"status": "result_recorded", "task_result": result}
