"""Isolated local test server for the live browser UI. Never use as production entry point."""
import asyncio
import json
import os
import secrets
import subprocess
import sys
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_browser import HTML

TEMP = tempfile.TemporaryDirectory(prefix="webapp-browser-smoke-")
os.environ.update(DATA_DIR=TEMP.name, AUTH_USER="browser-smoke", AUTH_PASSWORD_HASH="unused",
                  SECRET_KEY=secrets.token_hex(32), ALLOWED_ORIGINS="http://127.0.0.1:8791", PORT="8791",
                  PROJECT_ROOTS=TEMP.name, TELEGRAM_BOT_TOKEN="", TELEGRAM_ALLOWED_IDS="")
from app import main, auth
from app.bootstrap import initialize
state = initialize(main.app)


@asynccontextmanager
async def lifespan(app):
    yield
    await state.browser.close()
    TEMP.cleanup()


app = FastAPI(lifespan=lifespan)


@app.get("/fixture")
def fixture():
    return HTMLResponse(HTML)


@app.get("/test-login")
def login():
    response = RedirectResponse("/")
    response.set_cookie(auth.COOKIE_NAME, auth.make_token(state.cfg.secret_key, state.cfg.auth_user, 3600), httponly=True)
    return response


@app.post("/test-mcp")
async def mcp(request: Request):
    body = await request.json()
    sid = request.query_params.get("sid", "browser-smoke")  # another sid = another chat window
    config = state.browser.mcp_config(sid)
    state.mgr.workers[sid] = SimpleNamespace(busy=True, queue=asyncio.Queue())
    try:
        message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "browser", "arguments": body}}
        result = await asyncio.to_thread(subprocess.run, [config["command"], *config["args"]],
            input=json.dumps(message) + "\n", text=True, capture_output=True, timeout=65,
            env={**os.environ, **config["env"]})
        return json.loads(result.stdout)
    finally:
        state.mgr.workers.pop(sid, None)


app.mount("/", main.app)

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8791, log_level="warning")
