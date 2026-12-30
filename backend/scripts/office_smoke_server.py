"""Isolated UI fixture for the agents office: temporary data, scripted activity, no model calls.

    cd frontend && npx vite build --outDir <tmp>/office-dist
    FRONTEND_DIST=<tmp>/office-dist .venv/Scripts/python.exe scripts/office_smoke_server.py
    open http://127.0.0.1:8794/test-login

События идут через настоящий трекер (Activity.observe), то есть путь
трекер → WebSocket → страница проверяется целиком.
"""
import asyncio
import itertools
import os
import random
import secrets
import sys
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock

import uvicorn
from fastapi import FastAPI
from fastapi.responses import RedirectResponse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
TEMP = tempfile.TemporaryDirectory(prefix="office-smoke-")
os.environ.update(DATA_DIR=TEMP.name, AUTH_USER="smoke", AUTH_PASSWORD_HASH="unused",
                  SECRET_KEY=secrets.token_hex(32), ALLOWED_ORIGINS="http://127.0.0.1:8794", PORT="8794",
                  PROJECT_ROOTS=TEMP.name, TELEGRAM_BOT_TOKEN="", TELEGRAM_ALLOWED_IDS="")

from app import main, auth  # noqa: E402
from app.bootstrap import initialize
from app import sessinfo
state = initialize(main.app)

sessinfo.list_sessions = lambda *args: []
sessinfo.get_session_info = lambda *args: None
state.mgr.codex_limits.get = AsyncMock(return_value=None)
activity = state.mgr.activity

CHATS = {
    "office-1": ("claude", "Рефакторинг авторизации"),
    "office-2": ("codex", "Парсер прайс-листов"),
    "office-3": ("claude", "https://linear.app/acme/issue/SL-1234/очень-длинное-название-задачи Мой друг сделал себе такую штуку, можем ли мы интегрировать её к нам в проект"),
    "office-4": ("codex", "Ночной бэкап базы"),
}
for sid, (engine, title) in CHATS.items():
    chat = state.mgr.conversations.create(sid, TEMP.name, engine,
                                         items=[{"kind": "user", "id": f"u-{sid}", "text": title, "images": 0}])
    chat.data["title"] = title
    chat.save()
    # Внутренний агент чата — его события трекер должен показать под id общего чата.
    chat.ensure_agent(engine)

TOOLS = [("Read", {"file_path": "src/auth/session.ts"}), ("Grep", {"pattern": "useStore"}),
         ("Bash", {"command": "npm run test"}), ("Edit", {"file_path": "backend/app/main.py"}),
         ("mcp__webapp_browser__browser", {"action": "navigate"}), ("mcp__claude_ai_Linear__save_issue", {}),
         ("WebSearch", {"query": "fastapi websocket backpressure"}), ("TodoWrite", {"todos": []})]


def ev(op, **fields):
    return {"type": "event", "ev": {"op": op, **fields}}


async def agent_loop(sid: str, seed: int):
    child = state.mgr.conversations.chats[sid].ensure_agent(CHATS[sid][0])
    rnd = random.Random(seed)
    counter = itertools.count()
    await asyncio.sleep(seed * 0.7)
    while True:
        activity.observe(child, ev("state", running=True, model="claude-opus-5-5" if CHATS[sid][0] == "claude" else "gpt-5.5-codex"))
        activity.quota_sample(child, {"five_hour": {"utilization": 0.30, "resetsAt": 4_000_000_000, "name": "5 ч"}})
        for _ in range(rnd.randint(3, 6)):
            await asyncio.sleep(rnd.uniform(1.5, 3.5))
            name, data = rnd.choice(TOOLS)
            tid = f"t{next(counter)}"
            activity.observe(child, ev("add", item={"kind": "tool", "id": tid, "name": name, "input": data, "result": None, "streaming": True}))
            if sid == "office-1" and rnd.random() < .5:
                task = f"task{next(counter)}"
                activity.observe(child, ev("add", item={"kind": "tool", "id": task, "name": "Task", "result": None, "streaming": True,
                                                        "input": {"subagent_type": "Explore", "description": "Найти все вызовы API"}}))
                for sub_tool in ("Grep", "Read", "Bash"):
                    await asyncio.sleep(1.2)
                    activity.subagent(child, task, sub_tool, {"pattern": "api(", "file_path": "src/api.ts", "command": "rg api("})
                activity.observe(child, ev("patch", id=task, set={"result": {"text": "ok", "is_error": False}}))
            if sid == "office-3" and rnd.random() < .35:
                activity.observe(child, ev("add", item={"kind": "permission", "id": f"perm:{tid}", "tool": "Bash"}))
                await asyncio.sleep(5)
                activity.observe(child, ev("patch", id=f"perm:{tid}", set={"state": "allowed"}))
            await asyncio.sleep(rnd.uniform(1, 2.5))
            activity.observe(child, ev("patch", id=tid, set={"result": {"text": "ok", "is_error": False}}))
            activity.observe(child, ev("add", item={"kind": "text", "id": f"x{tid}", "text": "", "streaming": True}))
        activity.quota_sample(child, {"five_hour": {"utilization": 0.30 + rnd.randint(1, 30) / 1000, "resetsAt": 4_000_000_000, "name": "5 ч"}})
        activity.observe(child, ev("add", item={"kind": "result", "id": f"r{next(counter)}", "duration_ms": 20000,
                                                "usage": {"input_tokens": 52000, "output_tokens": rnd.randint(800, 9000)}, "is_error": False}))
        activity.observe(child, ev("state", running=False))
        await asyncio.sleep(rnd.uniform(4, 9))


@asynccontextmanager
async def lifespan(app):
    tasks = [asyncio.create_task(agent_loop(sid, n)) for n, sid in enumerate(CHATS)]
    yield
    for task in tasks:
        task.cancel()
    await state.mgr.shutdown()
    TEMP.cleanup()


app = FastAPI(lifespan=lifespan)


@app.get("/test-login")
def login():
    response = RedirectResponse("/#/office")
    response.set_cookie(auth.COOKIE_NAME, auth.make_token(state.cfg.secret_key, state.cfg.auth_user, 3600), httponly=True)
    return response


app.mount("/", main.app)

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8794)
