from typing import Any

from app import orchestrator
from app.core.config import Config
from app.infrastructure.json_storage import read_json, save_json


class SessionPreferences:
    """Модель и режим разрешений для каждой сессии (data/prefs.json)."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.path = cfg.data_dir / "prefs.json"
        self.defaults_path = cfg.data_dir / "agent-defaults.json"
        self.data: dict[str, dict] = read_json(self.path, {})
        self.defaults: dict[str, dict] = read_json(self.defaults_path, {})

    def initialize(self, sid: str, engine: str) -> None:
        """Copy agent defaults once; later selections must not alter existing sessions."""
        defaults = self.defaults.get(engine, {})
        self.set(
            sid,
            model=defaults.get("model") or (self.cfg.model if engine == "claude" else None) or "default",
            effort=defaults.get("effort") or "default",
            mode="acceptEdits" if engine == "codex" else self.cfg.permission_mode,
        )

    def remember(self, sid: str, engine: str) -> None:
        prefs = self.get(sid)
        defaults = {
            **self.defaults,
            engine: {"model": prefs["model"] or "default", "effort": prefs["effort"] or "default"},
        }
        save_json(self.defaults_path, defaults, indent=1)
        self.defaults = defaults

    def get(self, sid: str) -> dict:
        p = self.data.get(sid, {})
        model = p.get("model") or self.cfg.model
        effort = p.get("effort")
        return {
            "model": None if model == "default" else model,
            "mode": p.get("mode") or self.cfg.permission_mode,
            "effort": None if effort in (None, "", "default") else effort,
            **({"orchestrator": lead} if (lead := orchestrator.clean(p.get("orchestrator"))) else {}),
        }

    def set(self, sid: str, **kw: Any) -> None:
        record = {**self.data.get(sid, {}), **{k: v for k, v in kw.items() if v is not None}}
        save_json(self.path, {**self.data, sid: record}, indent=1)
        self.data[sid] = record
