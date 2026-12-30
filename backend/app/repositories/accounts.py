import json
import re
from collections.abc import Iterable
from dataclasses import asdict, replace
from pathlib import Path

from dotenv import dotenv_values

from app.entities.account import Account, system_account
from app.infrastructure.json_storage import read_json, save_json


class AccountRepository:
    """Accounts owns the lock covering mutations of the in-memory snapshot."""

    def __init__(self, data_dir: Path):
        self.path = data_dir / "accounts.json"

    def load(self, env_path: Path | None) -> tuple[dict[str, Account], dict, dict]:
        data = (
            json.loads(self.path.read_text("utf-8"))
            if self.path.exists()
            else self._migrate(self.path.parent, env_path)
        )
        for a in data["accounts"]:
            if a.get("kind") == "api":
                a["engine"] = "api"  # раньше провайдеры хранились как аккаунты Claude
            a["models"] = tuple(a.get("models") or ())
            a["manual_model_ids"] = tuple(a.get("manual_model_ids") or ())

        items = {a["id"]: Account(**a) for a in data["accounts"]}
        return items, data["default"], data["sessions"]

    def save(self, items: Iterable[Account], defaults: dict, sessions: dict) -> None:
        save_json(
            self.path, {"accounts": [asdict(a) for a in items], "default": defaults, "sessions": sessions}
        )

    def _migrate(self, data_dir: Path, env_path: Path | None) -> dict:
        env = dotenv_values(env_path, encoding="utf-8") if env_path and env_path.is_file() else {}
        legacy = read_json(data_dir / "profiles.json", {}) or {}
        limits_file = data_dir / "limits.json"
        limits = read_json(limits_file, {}) or {}
        conversations = data_dir / "conversations"
        legacy_keys = {
            match.group(1)
            for key in env
            if (match := re.fullmatch(r"PROFILE_(\d+)_(?:NAME|TOKEN|DESKTOP|EMAIL)", key))
        }
        system = system_account("claude")
        ids: dict[str, str] = {}
        items = []
        if legacy or legacy_keys or "windows" in limits or any(str(k).isdigit() for k in limits):
            ids["1"] = system.id
        for key in sorted(legacy_keys | ids.keys(), key=int):
            prefix = f"PROFILE_{key}_"
            name, token, desktop, email = [
                (env.get(prefix + k) or "").strip() for k in ("NAME", "TOKEN", "DESKTOP", "EMAIL")
            ]
            folders = tuple(p.strip() for p in desktop.split(";") if p.strip())
            if key == "1":
                items.append(replace(system, name=name or system.name, desktop=folders, email=email or None))
            elif token:
                ids[key] = f"c_legacy_{key}"
                items.append(
                    Account(
                        ids[key],
                        "claude",
                        name or f"Профиль {key}",
                        "token",
                        token=token,
                        desktop=folders,
                        email=email or None,
                    )
                )
        default = ids.get(str(legacy.get("active")), ids.get("1"))
        sessions = {
            sid: ids.get(str(old), default) for sid, old in (legacy.get("sessions") or {}).items() if default
        }
        if "windows" in limits:
            limits = {system.id: limits}
        else:
            limits = {
                ids.get(str(old), default) if str(old).isdigit() else old: value
                for old, value in limits.items()
            }
        if limits_file.exists() and limits:
            save_json(limits_file, limits)
        for path in conversations.glob("*.json"):
            chat = read_json(path)
            if not isinstance(chat, dict) or "profile" not in chat:
                continue
            old = str(chat["profile"])
            if old.isdigit():
                chat["profile"] = ids.get(old, default or system.id)
            chat.setdefault("accounts", {}).setdefault("claude", chat["profile"])
            save_json(path, chat)
        data = {
            "accounts": [asdict(a) for a in items],
            "default": {"claude": default, "codex": None},
            "sessions": sessions,
        }
        save_json(self.path, data)
        return data
