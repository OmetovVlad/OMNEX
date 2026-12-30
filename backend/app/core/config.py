"""Настройки из .env."""

from __future__ import annotations

import os
from dataclasses import field
from pathlib import Path

from dotenv.main import DotEnv
from pydantic.dataclasses import dataclass

ROOT = Path(__file__).resolve().parents[2]
ENV_PATH = ROOT / ".env"


def load_environment() -> None:
    """Load CLI environment before importing engine adapters. Existing process values win."""
    for name, value in DotEnv(ENV_PATH, encoding="utf-8", override=False).dict().items():
        if value is not None and not name.startswith("PROFILE_"):
            os.environ.setdefault(name, value)


PERMISSION_MODES = ("default", "acceptEdits", "plan", "bypassPermissions")


def norm_path(p: str) -> str:
    # Resolve symlinks/junctions in both roots and candidate paths.
    return os.path.normcase(os.path.normpath(os.path.realpath(p)))


def path_in_roots(path: str, roots: tuple[str, ...]) -> bool:
    if "*" in roots:
        return True
    p = Path(norm_path(path))
    return any(p.is_relative_to(Path(norm_path(root))) for root in roots)


def allowed_roots(cfg) -> tuple[str, ...]:
    """Все разрешённые корни: PROJECT_ROOTS, старые workspaces и chats."""
    return (*cfg.project_roots, str(cfg.data_dir / "workspaces"), str(cfg.data_dir / "chats"))


def _list(name: str, default: str = "") -> list[str]:
    return [x.strip() for x in os.getenv(name, default).split(",") if x.strip()]


def _roots() -> tuple[str, ...]:
    """PROJECT_ROOTS: папки через запятую, «~» раскрывается; по умолчанию ~/Projects."""
    return tuple(
        r if r == "*" else os.path.expanduser(r)
        for r in _list("PROJECT_ROOTS") or [str(Path.home() / "Projects")]
    )


def _bool(name: str, default: bool) -> bool:
    v = os.getenv(name)
    return default if v is None or not v.strip() else v.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Config:
    host: str
    port: int
    auth_user: str
    auth_password_hash: str = field(repr=False)
    totp_secret: str | None = field(repr=False)
    secret_key: bytes = field(repr=False)
    session_days: float
    cookie_secure: bool
    allowed_origins: frozenset[str]
    project_roots: tuple[str, ...]
    permission_mode: str
    model: str | None
    cli_path: str | None
    idle_timeout: float
    data_dir: Path
    tg_bot_token: str | None = field(repr=False)
    tg_allowed_ids: frozenset[int]
    terminal_enabled: bool = False

    def path_allowed(self, path: str | None) -> bool:
        if not path:
            return False
        # workspaces — старые простые чаты и рабочие каталоги сценариев, chats — новые простые чаты
        return path_in_roots(path, allowed_roots(self))


def load_config() -> Config:
    load_environment()
    missing = [n for n in ("AUTH_USER", "AUTH_PASSWORD_HASH", "SECRET_KEY") if not os.getenv(n, "").strip()]
    if missing:
        raise SystemExit(f"Не заданы {', '.join(missing)}. Запустите: python -m app.setup")

    mode = os.getenv("PERMISSION_MODE", "default").strip()
    if mode not in PERMISSION_MODES:
        raise SystemExit(f"PERMISSION_MODE должен быть одним из: {', '.join(PERMISSION_MODES)}")

    data_dir = ROOT / os.getenv("DATA_DIR", "data")
    data_dir.mkdir(parents=True, exist_ok=True)

    return Config(
        host=os.getenv("HOST", "127.0.0.1").strip(),
        port=int(os.getenv("PORT", "8787")),
        auth_user=os.getenv("AUTH_USER", "").strip(),
        auth_password_hash=os.getenv("AUTH_PASSWORD_HASH", "").strip(),
        totp_secret=os.getenv("TOTP_SECRET", "").strip() or None,
        secret_key=os.getenv("SECRET_KEY", "").strip().encode(),
        session_days=float(os.getenv("SESSION_DAYS", "30")),
        cookie_secure=_bool("COOKIE_SECURE", True),
        allowed_origins=frozenset(o.rstrip("/") for o in _list("ALLOWED_ORIGINS")),
        project_roots=_roots(),
        permission_mode=mode,
        model=os.getenv("CLAUDE_MODEL", "").strip() or None,
        cli_path=os.getenv("CLAUDE_CLI_PATH", "").strip() or None,
        idle_timeout=float(os.getenv("IDLE_TIMEOUT", "900")),
        data_dir=data_dir,
        tg_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", "").strip() or None,
        tg_allowed_ids=frozenset(int(x) for x in _list("TELEGRAM_ALLOWED_IDS")),
        terminal_enabled=_bool("WEBAPP_TERMINAL_ENABLED", False),
    )
