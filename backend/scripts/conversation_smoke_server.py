"""Isolated UI fixture: temporary data, fake agents, no production jobs or model calls."""
import asyncio
import os
import secrets
import sys
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, patch

import uvicorn
from fastapi import FastAPI
from fastapi.responses import RedirectResponse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
TEMP = tempfile.TemporaryDirectory(prefix="conversation-smoke-")
DATA, ROOT, DEMO = (Path(TEMP.name) / name for name in ("data", "projects", "projects/demo"))
for folder in (DATA, DEMO):
    folder.mkdir(parents=True, exist_ok=True)
os.environ.update(DATA_DIR=str(DATA), AUTH_USER="smoke", AUTH_PASSWORD_HASH="unused",
    SECRET_KEY=secrets.token_hex(32), ALLOWED_ORIGINS="http://127.0.0.1:8792", PORT="8792",
    PROJECT_ROOTS=str(ROOT), UPDATE_CHECK="0", TELEGRAM_BOT_TOKEN="", TELEGRAM_ALLOWED_IDS="")
from test_conversations import FakeWorker

# Accounts are migrated inside the temporary DATA_DIR; no CLI login is needed.
from app import main, auth
from app.bootstrap import initialize
from app import sessinfo
state = initialize(main.app)

sessinfo.list_sessions = lambda *args: []
sessinfo.get_session_info = lambda *args: None
state.mgr.codex_limits.get = AsyncMock(return_value=None)
patch("app.runner.Worker", FakeWorker).start()
patch("app.runner.CodexWorker", FakeWorker).start()
patch("app.runner.make_codex_worker", FakeWorker).start()  # Codex запускается через фабрику app-server
project = state.mgr.projects.create("Демо", [str(DEMO)])
chat = state.mgr.conversations.create("smoke-chat", str(DEMO), "claude", project_id=project["id"])


@asynccontextmanager
async def lifespan(app):
    yield
    await state.mgr.shutdown()
    TEMP.cleanup()


app = FastAPI(lifespan=lifespan)


@app.get("/test-login")
def login():
    response = RedirectResponse("/#/s/smoke-chat")
    response.set_cookie(auth.COOKIE_NAME, auth.make_token(state.cfg.secret_key, state.cfg.auth_user, 3600), httponly=True)
    return response


@app.post("/test-hold")
async def hold(on: bool):
    if on:
        FakeWorker.gate = asyncio.Event()
    elif FakeWorker.gate:
        FakeWorker.gate.set()
        FakeWorker.gate = None


app.mount("/", main.app)

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8792)
