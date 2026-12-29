"""Live smoke of scenarios: temporary data and repository, real Claude sessions (cheap model), real UI.

    FRONTEND_DIST=../frontend/.scenario-dist .venv/Scripts/python.exe scripts/scenarios_smoke_server.py
    open http://127.0.0.1:8796/test-login

Git publishes into a local bare remote inside the temporary folder. Linear is off unless SMOKE_LINEAR_KEY is set;
SMOKE_EXTRA_ROOTS adds allowed project folders (read-only checks on a real repository).
"""
import os
import secrets
import sys
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.responses import RedirectResponse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
BASE = Path(os.environ.get("SMOKE_TMP", "D:/Projects/tmp"))
BASE.mkdir(parents=True, exist_ok=True)
TEMP = tempfile.TemporaryDirectory(prefix="scenarios-smoke-", dir=BASE, ignore_cleanup_errors=True)
ROOT = Path(TEMP.name)
PORT = int(os.environ.get("SMOKE_PORT", "8796"))
os.environ.update(DATA_DIR=str(ROOT / "data"), AUTH_USER="smoke", AUTH_PASSWORD_HASH="unused",
                  SECRET_KEY=secrets.token_hex(32), ALLOWED_ORIGINS=f"http://127.0.0.1:{PORT}", PORT=str(PORT),
                  PROJECT_ROOTS=",".join(filter(None, [str(ROOT), os.environ.get("SMOKE_EXTRA_ROOTS", "")])),
                  TELEGRAM_BOT_TOKEN="", TELEGRAM_ALLOWED_IDS="", LINEAR_API_KEY=os.environ.get("SMOKE_LINEAR_KEY", ""))

from test_scenarios import make_repo  # noqa: E402

from app import auth, main  # noqa: E402
from app.bootstrap import initialize
state = initialize(main.app)

REPO, REMOTE = make_repo(ROOT)
MODEL = os.environ.get("SMOKE_MODEL", "haiku")

scenario = state.scenarios.create(data={
    "name": "Smoke: файл → ревью → ОК → test",
    "description": "Живая проверка: агент создаёт файл, ревьюер смотрит, после ОК — push и merge в test.",
    "project": {"cwd": str(REPO), "base_branch": "prod", "remote": "origin", "protected_branches": ["prod"],
                "workspace": {"copy_files": [".env.local"], "link_dirs": ["node_modules"], "install": "", "env": {}}},
    "agent_defaults": {"account": None, "model": MODEL, "effort": "low"},
    "steps": [
        {"id": "branch", "type": "git", "title": "Ветка", "config": {"action": "prepare", "branch": "feature/smoke-{{run.id}}"}},
        {"id": "develop", "type": "agent", "title": "Разработка", "max_visits": 4,
         "config": {"prompt": "Создай в корне файл hello.txt с одной строкой: {{input.text}}\nЗатем закоммить его: "
                              "git add hello.txt && git commit -m \"smoke: hello\". Больше ничего не делай.",
                    "followup": "Пользователь просит доработать: {{feedback}}\nВнеси правку в hello.txt и закоммить.",
                    "session": "continue", "timeout": 10, "model": MODEL, "effort": "low",
                    "verdicts": {"accepted": "✅", "question": "❓"}},
         "on": {"question": "@ask", "done": "review"}},
        {"id": "review", "type": "agent", "title": "Ревью", "max_visits": 4,
         "config": {"prompt": "Посмотри `git log --oneline -3` и файл hello.txt. Ничего не меняй. Если файл есть и "
                              "закоммичен — «Вердикт: ✅ принято», иначе «Вердикт: 🔁 нужны правки».",
                    "access": "read", "timeout": 10, "model": MODEL, "effort": "low",
                    "verdicts": {"accepted": "✅", "changes": "🔁"}},
         "on": {"changes": "develop"}},
        {"id": "check", "type": "command", "title": "Проверка", "config": {"run": "git log --oneline -3", "timeout": 2}},
        {"id": "approve", "type": "approval", "title": "Ваша проверка",
         "config": {"title": "Smoke готов — проверьте", "body": "{{steps.develop.output}}\n\nРевью: {{steps.review.data.verdict}}"},
         "on": {"approved": "push", "rework": "develop"}},
        {"id": "push", "type": "git", "title": "Push", "config": {"action": "push"}},
        {"id": "merge", "type": "git", "title": "Merge в test", "config": {"action": "merge", "target": "test"}},
        {"id": "note", "type": "notify", "title": "Готово", "config": {"text": "Готово: {{branch}} в test"}},
    ]})
state.scenarios.create(template="soundlink-linear")


@asynccontextmanager
async def lifespan(app):
    async with main.lifespan(main.app):
        yield
    TEMP.cleanup()


app = FastAPI(lifespan=lifespan)


@app.get("/test-login")
def login():
    response = RedirectResponse("/#/scenarios")
    response.set_cookie(auth.COOKIE_NAME, auth.make_token(state.cfg.secret_key, state.cfg.auth_user, 3600), httponly=True)
    return response


@app.get("/test-info")
def info():
    return {"root": str(ROOT), "repo": str(REPO), "remote": str(REMOTE), "scenario": scenario["id"]}


app.mount("/", main.app)

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=PORT)
