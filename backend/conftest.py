"""Use disposable homes before importing any application modules during collection."""

import os
import tempfile
from pathlib import Path

_home = tempfile.TemporaryDirectory(prefix="omnex-tests-")
root = Path(_home.name)
os.environ.update(
    HOME=str(root),
    USERPROFILE=str(root),
    DATA_DIR=str(root / "data"),
    PROJECT_ROOTS=str(root),
    CLAUDE_CONFIG_DIR=str(root / ".claude"),
    CODEX_HOME=str(root / ".codex"),
    AUTH_USER="test",
    AUTH_PASSWORD_HASH="invalid",
    SECRET_KEY="test",
    TELEGRAM_BOT_TOKEN="",
    TELEGRAM_ALLOWED_IDS="",
    TOTP_SECRET="",
)

# All test processes use disposable settings, even when a developer has a backend/.env.
from app.core import config  # noqa: E402

config.ENV_PATH = root / ".env"
