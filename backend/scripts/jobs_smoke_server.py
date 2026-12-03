"""Isolated UI fixture for scheduled jobs: temporary data, fake Desktop, no schedulers or model calls.

    FRONTEND_DIST=<собранный фронт> .venv/Scripts/python.exe scripts/jobs_smoke_server.py
    node ../frontend/scripts/smoke-jobs.mjs
"""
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

main.sessinfo.list_sessions = lambda *args: []
main.sessinfo.get_session_info = lambda *args: None
main.mgr.codex_limits.get = AsyncMock(return_value=None)
patch("app.runner.Worker", FakeWorker).start()
patch("app.runner.CodexWorker", FakeWorker).start()

now = time.time()
main.mgr.conversations.create("smoke-chat", TEMP.name, "claude", items=[
    {"kind": "user", "id": "u1", "text": "Обычный чат", "images": 0},
    {"kind": "text", "id": "t1", "text": "Ответ в обычном чате"},
])

# Задание Codex с двумя запусками: их чаты должны жить внутри задания
job_id = main.codex_tasks.create({"name": "Codex контент", "cwd": TEMP.name, "prompt": "Подготовь контент",
                                  "schedule": {"kind": "daily", "time": "09:00"}})
runs = []
for n, sid in enumerate(("codex-run-1", "codex-run-2"), 1):
    data = main.mgr.codex.create(sid, TEMP.name)
    data.update(job_id=job_id, items=[
        {"kind": "user", "id": f"u{n}", "text": f"Запуск задания {n}", "images": 0},
        {"kind": "text", "id": f"t{n}", "text": f"Результат запуска {n}"},
        {"kind": "result", "id": f"r{n}", "duration_ms": 1000, "num_turns": 1, "is_error": False,
         "usage": None, "subtype": "success", "errors": None},
    ])
    main.mgr.codex.save(data)
    runs.append({"at": now - 3600 * n, "sid": sid, "title": "Codex контент", "status": "started"})
main.codex_tasks.get(job_id)["runs"] = runs
main.codex_tasks._save()

main.desktop.list = lambda: {"tasks": [{
    "id": "claude-digest", "name": "Claude сводка", "prompt": "Сводка по логам", "description": "Claude сводка",
    "missing_file": False, "cwd": TEMP.name, "schedule": {"kind": "daily", "time": "08:00"},
    "describe": "Каждый день в 08:00", "enabled": True, "model": None, "mode": "acceptEdits",
    "next_run": now + 3600, "last_run": None, "created": 1, "runs": [],
}], "status": {"state": "idle", "error": None, "at": None}, "found": True, "desktop_running": None}
main.desktop.run_links = lambda: {}


@asynccontextmanager
async def lifespan(app):
    yield
    await main.mgr.shutdown()
    TEMP.cleanup()


app = FastAPI(lifespan=lifespan)


@app.get("/test-login")
def login():
    response = RedirectResponse("/#/s/smoke-chat")
    response.set_cookie(auth.COOKIE_NAME, auth.make_token(main.cfg.secret_key, main.cfg.auth_user, 3600), httponly=True)
    return response


app.mount("/", main.app)

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8793)
