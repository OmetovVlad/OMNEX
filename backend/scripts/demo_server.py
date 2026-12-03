"""Демо-режим для скриншотов README: выдуманные проекты и чаты, без реальных данных и вызовов моделей.

Запускайте с отдельной домашней папкой — тогда история Claude/Codex, навыки, аккаунты и задания Desktop
читаются из пустой папки, а не из вашего профиля:

    HOME=/home/demo FRONTEND_DIST=../frontend/dist .venv/bin/python scripts/demo_server.py
    откройте http://127.0.0.1:8796/demo-login
"""
import os
import secrets
import subprocess
import sys
import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, patch

import uvicorn
from fastapi import FastAPI
from fastapi.responses import RedirectResponse

HOME = Path.home()
PORT = int(os.getenv("DEMO_PORT", "8796"))
PROJECTS = HOME / "Projects"
TEMP = tempfile.TemporaryDirectory(prefix="omnex-demo-")
os.environ.update(
    DATA_DIR=TEMP.name, AUTH_USER="demo", AUTH_PASSWORD_HASH="unused", SECRET_KEY=secrets.token_hex(32),
    ALLOWED_ORIGINS=f"http://127.0.0.1:{PORT},http://localhost:{PORT}", PORT=str(PORT), COOKIE_SECURE="false",
    PROJECT_ROOTS=str(PROJECTS), TELEGRAM_BOT_TOKEN="", TELEGRAM_ALLOWED_IDS="",
    DESKTOP_USER_DATA=str(Path(TEMP.name) / "desktop"), DESKTOP_ACCOUNT_ID="demo", DESKTOP_ORG_ID="demo",
    CLAUDE_CONFIG_DIR=str(HOME / ".claude"), CODEX_HOME=str(HOME / ".codex"),
    PC_NAME="my-laptop")  # иначе в интерфейсе видно имя настоящего компьютера
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

# --- проекты на диске: файлы и git с незакоммиченными правками для панели git ---

FILES = {
    "acme-shop": {
        "package.json": '{\n  "name": "acme-shop",\n  "private": true,\n  "scripts": {\n    "dev": "next dev",\n'
                        '    "test": "vitest run"\n  }\n}\n',
        "README.md": "# Acme Shop\n\nИнтернет-магазин на Next.js.\n",
        "src/lib/cart.ts": "export type Line = { sku: string; price: number; qty: number }\n\n"
                           "export function total(lines: Line[]): number {\n"
                           "  return lines.reduce((sum, l) => sum + l.price * l.qty, 0)\n}\n",
        "src/app/checkout/page.tsx": "export default function Checkout() {\n  return <h1>Оформление заказа</h1>\n}\n",
        "src/lib/cart.test.ts": "import { total } from './cart'\n\ntest('total', () => {\n"
                                "  expect(total([{ sku: 'a', price: 100, qty: 2 }])).toBe(200)\n})\n",
    },
    "billing-api": {
        "pyproject.toml": '[project]\nname = "billing-api"\nversion = "0.4.0"\n',
        "app/main.py": "from fastapi import FastAPI\n\napp = FastAPI(title='Billing API')\n",
        "app/invoices.py": "def invoice_total(items):\n    return round(sum(i.price * i.qty for i in items), 2)\n",
        "tests/test_invoices.py": "def test_total():\n    assert True\n",
    },
    "landing": {"index.html": "<!doctype html>\n<title>Acme</title>\n", "styles.css": "body { margin: 0 }\n"},
    "mobile-app": {"App.tsx": "export default function App() { return null }\n", "package.json": "{}\n"},
}

CHANGES = {  # незакоммиченные правки в acme-shop: то, что «сделал агент» в главном чате
    "src/lib/cart.ts": "import { applyPromo, type Promo } from './promo'\n\n"
                       "export type Line = { sku: string; price: number; qty: number }\n\n"
                       "export function total(lines: Line[], promo?: Promo): number {\n"
                       "  const sum = lines.reduce((acc, l) => acc + l.price * l.qty, 0)\n"
                       "  return promo ? applyPromo(sum, promo) : sum\n}\n",
    "src/lib/promo.ts": "export type Promo = { code: string; percent?: number; amount?: number; minTotal?: number }\n\n"
                        "export function applyPromo(sum: number, promo: Promo): number {\n"
                        "  if (promo.minTotal && sum < promo.minTotal) return sum\n"
                        "  const off = promo.percent ? Math.round(sum * promo.percent / 100) : promo.amount ?? 0\n"
                        "  return Math.max(0, sum - off)\n}\n",
    "src/lib/promo.test.ts": "import { applyPromo } from './promo'\n\n"
                             "test('percent', () => expect(applyPromo(1000, { code: 'SALE10', percent: 10 })).toBe(900))\n"
                             "test('min total', () => expect(applyPromo(500, { code: 'BIG', amount: 300, minTotal: 1000 })).toBe(500))\n"
                             "test('never negative', () => expect(applyPromo(100, { code: 'X', amount: 500 })).toBe(0))\n",
}


def git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "Demo", "GIT_AUTHOR_EMAIL": "demo@example.com",
                        "GIT_COMMITTER_NAME": "Demo", "GIT_COMMITTER_EMAIL": "demo@example.com"})


def make_projects() -> None:
    for name, files in FILES.items():
        root = PROJECTS / name
        if (root / ".git").exists():
            continue
        for rel, text in files.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text, "utf-8")
        git(root, "init", "-q", "-b", "main")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "Первая версия")
        if name == "acme-shop":
            (root / "README.md").write_text(FILES[name]["README.md"] + "\n## Запуск\n\n```bash\nnpm run dev\n```\n", "utf-8")
            git(root, "commit", "-q", "-am", "README: как запустить")
            git(root, "checkout", "-q", "-b", "feature/promo-codes")
            for rel, text in CHANGES.items():
                (root / rel).write_text(text, "utf-8")


make_projects()

from test_conversations import FakeWorker  # noqa: E402

from app import accounts as accounts_module, auth, main  # noqa: E402

patch.object(accounts_module, "probe", return_value=("ok", "you@example.com")).start()
main.sessinfo.list_sessions = lambda *args: []
main.sessinfo.get_session_info = lambda *args: None
main.mgr.codex_limits.get = AsyncMock(return_value=None)
patch("app.runner.Worker", FakeWorker).start()
patch("app.runner.CodexWorker", FakeWorker).start()


# --- чаты ---

def tool(tid, name, input, text="", error=False):
    return {"kind": "tool", "id": tid, "name": name, "input": input, "result": {"text": text, "is_error": error}}


ACME = str(PROJECTS / "acme-shop")
MAIN_CHAT = [
    {"kind": "user", "id": "u1", "images": 0,
     "text": "Добавь в корзину промокоды: процент или фиксированная сумма, с минимальной суммой заказа. И тесты."},
    {"kind": "thinking", "id": "th1",
     "text": "Нужен отдельный модуль promo.ts, total() принимает необязательный промокод. "
             "Скидка не должна уводить сумму в минус."},
    tool("t1", "TodoWrite", {"todos": [
        {"content": "Модуль promo.ts: процент, сумма, минимальный заказ", "status": "completed", "activeForm": ""},
        {"content": "Подключить промокод к total()", "status": "completed", "activeForm": ""},
        {"content": "Тесты на краевые случаи", "status": "completed", "activeForm": ""},
    ]}, "Список задач обновлён"),
    tool("t2", "Read", {"file_path": f"{ACME}/src/lib/cart.ts"}, FILES["acme-shop"]["src/lib/cart.ts"]),
    tool("t3", "Write", {"file_path": f"{ACME}/src/lib/promo.ts", "content": CHANGES["src/lib/promo.ts"]},
         "Файл создан"),
    tool("t4", "Edit", {"file_path": f"{ACME}/src/lib/cart.ts",
                        "old_string": "export function total(lines: Line[]): number {\n"
                                      "  return lines.reduce((sum, l) => sum + l.price * l.qty, 0)\n}",
                        "new_string": "export function total(lines: Line[], promo?: Promo): number {\n"
                                      "  const sum = lines.reduce((acc, l) => acc + l.price * l.qty, 0)\n"
                                      "  return promo ? applyPromo(sum, promo) : sum\n}"},
         "Файл изменён"),
    tool("t5", "Write", {"file_path": f"{ACME}/src/lib/promo.test.ts", "content": CHANGES["src/lib/promo.test.ts"]},
         "Файл создан"),
    tool("t6", "Bash", {"command": "npm test", "description": "Запустить тесты"},
         " ✓ src/lib/cart.test.ts (1 test) 3ms\n ✓ src/lib/promo.test.ts (3 tests) 4ms\n\n"
         " Test Files  2 passed (2)\n      Tests  4 passed (4)\n   Duration  412ms"),
    {"kind": "text", "id": "a1", "text":
        "Готово — промокоды работают, все 4 теста проходят.\n\n"
        "**Что сделано**\n\n"
        "| Файл | Изменение |\n|---|---|\n"
        "| `src/lib/promo.ts` | новый модуль: скидка в процентах или суммой, минимальный заказ |\n"
        "| `src/lib/cart.ts` | `total()` принимает необязательный промокод |\n"
        "| `src/lib/promo.test.ts` | тесты: процент, минимальная сумма, скидка не уходит в минус |\n\n"
        "Пример:\n\n```ts\ntotal(lines, { code: 'SALE10', percent: 10 }) // 1000 → 900\n```\n\n"
        "Изменения в ветке `feature/promo-codes`, пока не закоммичены — посмотрите их на панели git."},
    {"kind": "result", "id": "r1", "duration_ms": 48200, "num_turns": 9, "is_error": False,
     "usage": {"input_tokens": 18400, "output_tokens": 2100}, "subtype": "success", "errors": None},
]

OTHER_CHATS = [
    ("billing-api", "codex", "Ошибка округления в счетах", [
        {"kind": "user", "id": "u1", "images": 0, "text": "В счетах иногда выходит 99.99 вместо 100.00. Найди причину."},
        tool("t1", "Grep", {"pattern": "round\\(", "path": "app"}, "app/invoices.py:2:    return round(sum(...), 2)"),
        {"kind": "text", "id": "a1", "text": "Причина — сложение `float`. Перевёл суммы на `Decimal` "
                                              "с `ROUND_HALF_UP`, добавил тест на 0.1 + 0.2."},
    ], 25),
    ("landing", "claude", "Адаптивная вёрстка для мобильных", [
        {"kind": "user", "id": "u1", "images": 0, "text": "Сделай лендинг удобным на телефонах."},
        {"kind": "text", "id": "a1", "text": "Перестроил сетку на `grid`, меню свернул в бургер, "
                                              "проверил ширины 360–1440 px во встроенном браузере."},
    ], 90),
    ("mobile-app", "codex", "Push-уведомления о статусе заказа", [
        {"kind": "user", "id": "u1", "images": 0, "text": "Добавь push-уведомления, когда заказ отправлен."},
        {"kind": "text", "id": "a1", "text": "Подключил Expo Notifications и обработчик события `order.shipped`."},
    ], 240),
    ("acme-shop", "claude", "Обновить зависимости", [
        {"kind": "user", "id": "u1", "images": 0, "text": "Обнови зависимости и проверь, что сборка проходит."},
        {"kind": "text", "id": "a1", "text": "Обновил 14 пакетов, сборка и тесты проходят."},
    ], 1440),
]


def add_chat(sid, folder, engine, title, items, minutes_ago, model):
    chat = main.mgr.conversations.create(sid, str(PROJECTS / folder), engine, items)
    stamp = int((time.time() - minutes_ago * 60) * 1000)
    chat.data.update(title=title, created=stamp - 600_000, updated=stamp)
    chat.data["agents"][engine]["state"] = {"context": 46_000, "model": model}
    chat.save()


add_chat("promo-codes", "acme-shop", "claude", "Промокоды в корзине", MAIN_CHAT, 2, "opus")
for index, (folder, engine, title, items, minutes) in enumerate(OTHER_CHATS):
    add_chat(f"demo-{index}", folder, engine, title, items, minutes, "opus" if engine == "claude" else "gpt-5-codex")

for job in ({"name": "Утренний отчёт по ошибкам", "prompt": "Собери ошибки из логов за ночь и кратко опиши.",
             "cwd": str(PROJECTS / "billing-api"), "schedule": {"kind": "daily", "time": "09:00"}},
            {"name": "Проверка зависимостей", "prompt": "Найди устаревшие и уязвимые пакеты.",
             "cwd": str(PROJECTS / "acme-shop"), "schedule": {"kind": "weekly", "days": [0], "time": "10:00"}}):
    try:
        main.codex_tasks.create(job)
    except Exception as exc:  # задания — только для красоты, без них демо работает
        print("demo job skipped:", exc)


@asynccontextmanager
async def lifespan(app):
    yield
    await main.mgr.shutdown()
    TEMP.cleanup()


app = FastAPI(lifespan=lifespan)


@app.get("/demo-login")
def login(chat: str = "promo-codes"):
    response = RedirectResponse(f"/#/s/{chat}")
    response.set_cookie(auth.COOKIE_NAME, auth.make_token(main.cfg.secret_key, main.cfg.auth_user, 86400, mfa=True),
                        httponly=True)
    return response


app.mount("/", main.app)

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=PORT)
