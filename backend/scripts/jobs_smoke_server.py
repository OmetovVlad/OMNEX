"""Isolated UI fixture for scheduled jobs: temporary data, no schedulers or model calls.

    FRONTEND_DIST=<собранный фронт> .venv/Scripts/python.exe scripts/jobs_smoke_server.py
    node ../frontend/scripts/smoke-jobs.mjs
"""
import asyncio
import os
import secrets
import sys
import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, patch

import uvicorn
from fastapi import FastAPI
from fastapi.responses import RedirectResponse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
TEMP = tempfile.TemporaryDirectory(prefix="jobs-smoke-")
os.environ.update(DATA_DIR=TEMP.name, AUTH_USER="smoke", AUTH_PASSWORD_HASH="unused",
    SECRET_KEY=secrets.token_hex(32), ALLOWED_ORIGINS="http://127.0.0.1:8793", PORT="8793",
    PROJECT_ROOTS=TEMP.name, TELEGRAM_BOT_TOKEN="", TELEGRAM_ALLOWED_IDS="")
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

now = time.time()
state.mgr.conversations.create("smoke-chat", TEMP.name, "claude", items=[
    {"kind": "user", "id": "u1", "text": "Обычный чат", "images": 0},
    {"kind": "text", "id": "t1", "text": "Ответ в обычном чате"},
])

# Задание Codex с двумя запусками: их чаты должны жить внутри задания
job_id = state.jobs["codex"].create({"name": "Codex контент", "cwd": TEMP.name, "prompt": "Подготовь контент",
                                     "schedule": {"kind": "daily", "time": "09:00"}})
runs = []
for n, sid in enumerate(("codex-run-1", "codex-run-2"), 1):
    data = state.mgr.codex.create(sid, TEMP.name)
    data.update(job_id=job_id, items=[
        {"kind": "user", "id": f"u{n}", "text": f"Запуск задания {n}", "images": 0},
        {"kind": "text", "id": f"t{n}", "text": f"Результат запуска {n}"},
        {"kind": "result", "id": f"r{n}", "duration_ms": 1000, "num_turns": 1, "is_error": False,
         "usage": None, "subtype": "success", "errors": None},
    ])
    state.mgr.codex.save(data)
    runs.append({"at": now - 3600 * n, "sid": sid, "title": "Codex контент", "status": "started"})
state.jobs["codex"].get(job_id)["runs"] = runs
state.jobs["codex"]._save()

state.jobs["claude"].create({"name": "Claude сводка", "cwd": TEMP.name, "prompt": "Сводка по логам",
                            "schedule": {"kind": "daily", "time": "08:00"}})

# API-провайдер и задание на нём: модели берутся из списка провайдера, запуск — общий чат.
with patch("app.integrations.providers.fetch_models", return_value=[
        {"value": "openrouter/sonoma", "displayName": "Sonoma"},
        {"value": "openrouter/auto", "displayName": "Auto"}]):
    api_account = asyncio.run(state.mgr.accounts.create_api("OpenRouter", "https://openrouter.ai/api/v1", "smoke-token"))
api_job_id = state.jobs["api"].create({"name": "OpenRouter сводка", "cwd": TEMP.name, "prompt": "Сводка через API",
                                       "schedule": {"kind": "daily", "time": "07:00"}, "mode": "acceptEdits",
                                       "model": "openrouter/sonoma"})
api_run = "api-run-1"
state.mgr.conversations.create(api_run, TEMP.name, "api", items=[
    {"kind": "user", "id": "u1", "text": "Запуск API-задания", "images": 0, "engine": "api"},
    {"kind": "text", "id": "t1", "text": "Результат API-запуска", "engine": "api"},
])
state.jobs["api"].get(api_job_id)["runs"] = [{"at": now - 60, "sid": api_run, "title": "OpenRouter сводка", "status": "started"}]
state.jobs["api"]._save()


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


app.mount("/", main.app)

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8793)
