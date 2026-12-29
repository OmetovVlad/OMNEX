"""Живая проверка исполнителей: изолированные данные, настоящие Claude Code / Codex CLI.

    cd frontend && npx vite build --outDir <tmp>/agents-dist
    FRONTEND_DIST=<tmp>/agents-dist .venv/Scripts/python.exe scripts/agents_smoke_server.py
    open http://127.0.0.1:8795/test-login        (интерфейс)
    .venv/Scripts/python.exe scripts/agents_smoke_drive.py claude|codex   (сценарий по WebSocket)

Чаты и реестр исполнителей — во временной папке; модели вызываются по-настоящему
(аккаунты — системные ~/.claude и ~/.codex), поэтому сценарии держим короткими.
"""
import os
import secrets
import sys
import tempfile
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.responses import RedirectResponse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
TEMP = tempfile.TemporaryDirectory(prefix="agents-smoke-")
PROJECT = Path(TEMP.name) / "project"
PROJECT.mkdir()
(PROJECT / "notes.txt").write_text("alpha\nbeta\ngamma\n", "utf-8")
os.environ.update(DATA_DIR=str(Path(TEMP.name) / "data"), AUTH_USER="smoke", AUTH_PASSWORD_HASH="unused",
                  SECRET_KEY=secrets.token_hex(32), ALLOWED_ORIGINS="http://127.0.0.1:8795", PORT="8795",
                  PROJECT_ROOTS=TEMP.name, TELEGRAM_BOT_TOKEN="", TELEGRAM_ALLOWED_IDS="",
                  PERMISSION_MODE="bypassPermissions")

from app import auth, main  # noqa: E402
from app.bootstrap import initialize
state = initialize(main.app)
from app.accounts import Account, system_account  # noqa: E402

# Системный ~/.claude может быть не залогинен: берём папку управляемого аккаунта рабочего сервера
# (только чтение входа; сессии и так общие — ~/.claude/projects).
CLAUDE_DIR = os.getenv("SMOKE_CLAUDE_ACCOUNT_DIR")
if CLAUDE_DIR:
    _claude = Account("c_smoke", "claude", "Smoke", "managed", dir=CLAUDE_DIR)
    state.mgr.account_for = lambda sid, engine: _claude if engine == "claude" else system_account(engine)
    _prepare = state.mgr.accounts.prepare
    state.mgr.accounts.prepare = lambda account: None if account.id == "c_smoke" else _prepare(account)

app = FastAPI(lifespan=main.app.router.lifespan_context)
app.state.container = state


@app.get("/test-login")
def login():
    response = RedirectResponse("/")
    response.set_cookie(auth.COOKIE_NAME, auth.make_token(state.cfg.secret_key, state.cfg.auth_user, 3600), httponly=True)
    return response


@app.get("/test-token")
def token():
    return {"token": auth.make_token(state.cfg.secret_key, state.cfg.auth_user, 3600), "project": str(PROJECT)}


app.mount("/", main.app)

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8795)
