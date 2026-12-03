"""Read active context from Codex rollouts, independently of cumulative spend."""
from __future__ import annotations

import json
import uuid
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=128)
def _find_rollout(home: Path, thread: str) -> Path:
    # Thread IDs come from the CLI. Validate before using one in a glob.
    uuid.UUID(thread)
    for directory in ("sessions", "archived_sessions"):
        path = next((home / directory).rglob(f"rollout-*{thread}.jsonl"), None)
        if path is not None:
            return path
    raise FileNotFoundError(thread)  # Missing files must not be cached.


def _reverse_lines(path: Path):
    """Read the end first, without loading a potentially large rollout into memory."""
    with path.open("rb") as stream:
        position = stream.seek(0, 2)
        pending = b""
        while position:
            size = min(position, 65536)
            position -= size
            stream.seek(position)
            parts = (stream.read(size) + pending).split(b"\n")
            pending = parts[0]
            yield from reversed(parts[1:])
        if pending:
            yield pending


def read_context(home: Path, data: dict) -> dict:
    """Return the latest request's context and cache usage, never exec's session totals.

    Versioned fallback preserves new measurements if a rollout is unavailable, while
    discarding legacy `context` values copied from cumulative `turn.completed.usage`.
    """
    keys = ("context", "context_window", "context_usage", "context_model")
    state = {key: data.get(key) if data.get("context_version") == 1 else None for key in keys}
    state["context_version"] = 1
    thread = data.get("thread")
    if not thread:
        return state
    try:
        info = None
        for raw in _reverse_lines(_find_rollout(home, thread)):
            try:
                event = json.loads(raw)
            except (ValueError, UnicodeDecodeError):
                continue  # Includes a partially written final line.
            payload = event.get("payload") or {}
            if info is None:
                if event.get("type") == "compacted":
                    return {**state, "context": None, "context_usage": None}
                if event.get("type") != "event_msg" or payload.get("type") != "token_count":
                    continue
                candidate = payload.get("info")
                if not isinstance(candidate, dict) or not isinstance(candidate.get("last_token_usage"), dict):
                    continue
                info = candidate
                usage = info["last_token_usage"]
                total = usage.get("total_tokens")
                if not isinstance(total, int) or total < 0:
                    info = None
                    continue
                state.update(context=total, context_window=info.get("model_context_window"),
                             context_usage=usage, context_model=None)
            elif event.get("type") == "turn_context":
                state["context_model"] = payload.get("model")
                break
    except (OSError, ValueError):
        pass
    return state


def _window_name(minutes) -> str | None:
    if not isinstance(minutes, int) or minutes <= 0:
        return None
    return "Неделя" if minutes == 10080 else f"{minutes // 60} ч" if minutes % 60 == 0 else f"{minutes} мин"


def read_rate_limits(home: Path, data: dict, max_lines: int = 400) -> dict | None:
    """Last Codex subscription windows recorded in the thread rollout, in the WebApp limits format.

    The CLI writes them with every token_count event, so this costs no extra App Server call.
    Other limit buckets (for example "premium") carry no windows and are skipped.
    """
    thread = data.get("thread")
    if not thread:
        return None
    try:
        for index, raw in enumerate(_reverse_lines(_find_rollout(home, thread))):
            if index >= max_lines:
                break
            if b'"rate_limits"' not in raw:
                continue
            try:
                payload = json.loads(raw).get("payload") or {}
            except (ValueError, UnicodeDecodeError):
                continue
            limits = payload.get("rate_limits")
            if payload.get("type") != "token_count" or not isinstance(limits, dict) or limits.get("limit_id") not in (None, "codex"):
                continue
            windows = {}
            for key in ("primary", "secondary"):
                window = limits.get(key) or {}
                used = window.get("used_percent")
                if not isinstance(used, (int, float)) or not 0 <= used <= 100:
                    continue
                reset = window.get("resets_at")
                windows[key] = {"utilization": used / 100, "resetsAt": reset if isinstance(reset, int) else None,
                                "name": _window_name(window.get("window_minutes"))}
            if windows:
                return windows
    except (OSError, ValueError):
        pass
    return None
