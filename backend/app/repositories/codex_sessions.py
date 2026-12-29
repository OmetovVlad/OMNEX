from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from app import codex_history
from app.codex_context import read_context
from app.core.cli import SYSTEM_DIR
from app.infrastructure.json_storage import read_json, save_json


class CodexSessionRepository:
    """Чаты Codex на диске."""

    def __init__(self, data_dir: Path, account_for=None, *, native_allowed=None, home: Path | None = None):
        self.home = home or SYSTEM_DIR["codex"]
        self.dir = data_dir / "codex"
        self.dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.account_for = account_for
        self.native_allowed = native_allowed
        self._native_sessions: dict[str, codex_history.NativeCodexSession] = {}
        self._native_checked = float("-inf")
        self._hidden_path = data_dir / "codex-hidden-threads.json"
        hidden = read_json(self._hidden_path, [])
        self._hidden_threads = (
            {sid for sid in hidden if isinstance(sid, str)} if isinstance(hidden, list) else set()
        )

    def path(self, sid: str) -> Path:
        return self.dir / f"{sid}.json"

    def exists(self, sid: str) -> bool:
        return self.path(sid).is_file() or self._native().get(sid) is not None

    def _native(self) -> dict[str, codex_history.NativeCodexSession]:
        if self.native_allowed is None:
            return {}
        with self._lock:
            if time.monotonic() - self._native_checked >= 15:
                self._native_sessions = {
                    s.id: s
                    for s in codex_history.scan(self.home, self.native_allowed)
                    if s.id not in self._hidden_threads
                }
                self._native_checked = time.monotonic()
            return self._native_sessions

    def get(self, sid: str) -> dict | None:
        try:
            data = json.loads(self.path(sid).read_text("utf-8"))
        except FileNotFoundError:
            session = self._native().get(sid)
            if session is None:
                return None
            data = session.read()
        except (OSError, ValueError):
            return None
        account = self.account_for(sid) if self.account_for else None
        data.update(read_context(account.home if account else self.home, data))
        return data

    def save(self, data: dict) -> None:
        data["updated"] = int(time.time() * 1000)
        with self._lock:
            save_json(self.path(data["id"]), data, indent=None)

    def create(self, sid: str, cwd: str) -> dict:
        data: dict = {
            "id": sid,
            "cwd": cwd,
            "thread": None,
            "title": None,
            "created": int(time.time() * 1000),
            "items": [],
        }
        self.save(data)
        return data

    def delete(self, sid: str) -> None:
        path = self.path(sid)
        thread = (read_json(path, {}) or {}).get("thread") or sid
        with self._lock:
            if self.native_allowed is not None and thread not in self._hidden_threads:
                hidden = self._hidden_threads | {thread}
                save_json(self._hidden_path, sorted(hidden))
                self._hidden_threads = hidden
                self._native_sessions.pop(thread, None)
            path.unlink(missing_ok=True)

    def list(self) -> list[dict]:
        out = []
        for p in self.dir.glob("*.json"):
            try:
                d = json.loads(p.read_text("utf-8"))
            except (OSError, ValueError):
                continue
            first = next((i.get("text") for i in d.get("items", []) if i.get("kind") == "user"), None)
            out.append(
                {
                    "id": d["id"],
                    "cwd": d.get("cwd"),
                    "title": d.get("title") or (first or "")[:120] or "Без названия",
                    "updated": d.get("updated"),
                    "created": d.get("created"),
                    "empty": not d.get("items"),
                    "job_id": d.get("job_id"),
                    "thread": d.get("thread"),
                }
            )
        known = {value for row in out for value in (row["id"], row["thread"])}
        out.extend(
            {**s.summary(), "empty": False} for sid, s in self._native().copy().items() if sid not in known
        )
        return out
