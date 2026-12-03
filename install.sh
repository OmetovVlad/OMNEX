#!/usr/bin/env bash
# Установка OMNEX на macOS и Linux: окружение Python, зависимости, сборка интерфейса, первичная настройка.
# Повторный запуск безопасен: обновляет зависимости и пересобирает интерфейс, .env не трогает.
set -euo pipefail

cd "$(dirname "$0")"
ROOT="$(pwd)"

say() { printf '\n\033[1m%s\033[0m\n' "$*"; }
fail() { printf '\n\033[31mОшибка:\033[0m %s\n' "$*" >&2; exit 1; }

find_python() {
    local candidate
    for candidate in python3.13 python3.12 python3 python; do
        if command -v "$candidate" >/dev/null 2>&1 &&
            "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 12))' 2>/dev/null; then
            echo "$candidate"
            return 0
        fi
    done
    return 1
}

python_hint() {
    case "$(uname -s)" in
        Darwin) echo "Установите: brew install python@3.13" ;;
        *) echo "Установите Python 3.12+ (Ubuntu 24.04+: sudo apt install python3 python3-venv; иначе — через pyenv или uv)" ;;
    esac
}

say "Проверяю требования"
PYTHON="$(find_python)" || fail "Нужен Python 3.12 или новее. $(python_hint)"
echo "Python: $("$PYTHON" --version)"

command -v node >/dev/null 2>&1 || fail "Нужен Node.js 20+ (https://nodejs.org или nvm)."
NODE_MAJOR="$(node -p 'process.versions.node.split(".")[0]')"
[ "$NODE_MAJOR" -ge 20 ] || fail "Нужен Node.js 20+, сейчас $(node --version)."
echo "Node.js: $(node --version)"

command -v git >/dev/null 2>&1 || echo "Внимание: git не найден — git-панель работать не будет."
if ! command -v claude >/dev/null 2>&1 && ! command -v codex >/dev/null 2>&1; then
    echo "Внимание: не найдены ни Claude Code (claude), ни Codex CLI (codex)."
    echo "  Claude Code: curl -fsSL https://claude.ai/install.sh | bash   затем: claude (вход)"
fi

say "Окружение Python"
cd "$ROOT/backend"
if [ ! -x .venv/bin/python ]; then
    "$PYTHON" -m venv .venv || fail "Не удалось создать venv. На Debian/Ubuntu: sudo apt install python3-venv"
fi
# </dev/null: установщики не должны читать stdin, иначе съедят ответы для первичной настройки.
.venv/bin/python -m pip install --quiet --upgrade pip </dev/null
.venv/bin/python -m pip install --quiet -r requirements.txt </dev/null

say "Браузер для агентов (Playwright Chromium)"
BROWSER_OK=0
if .venv/bin/python -m playwright install chromium </dev/null &&
    .venv/bin/python -c '
import asyncio
from playwright.async_api import async_playwright
async def main():
    async with async_playwright() as p:
        await (await p.chromium.launch()).close()
asyncio.run(main())' </dev/null >/dev/null 2>&1; then
    BROWSER_OK=1
    echo "Chromium запускается."
else
    echo "Внимание: Chromium не запускается — встроенный браузер работать не будет (остальное работает)."
fi

say "Сборка интерфейса"
cd "$ROOT/frontend"
npm ci --no-audit --no-fund </dev/null
npm run build </dev/null

cd "$ROOT/backend"
if [ ! -f .env ] || ! grep -Eq '^AUTH_PASSWORD_HASH=.+' .env; then
    say "Первичная настройка: логин, пароль и 2FA"
    .venv/bin/python -m app.setup
fi

say "Готово"
if [ "$BROWSER_OK" = 0 ] && [ "$(uname -s)" = "Linux" ]; then
    echo "Для встроенного браузера поставьте системные библиотеки и запустите ./install.sh ещё раз:"
    echo "  Ubuntu/Debian: sudo apt-get install -y libatomic1 && sudo $ROOT/backend/.venv/bin/python -m playwright install-deps chromium"
    echo "  Другие дистрибутивы: установите libatomic и системные библиотеки Chromium (nss, atk, cups, libxkbcommon, gbm…)"
    echo
fi
echo "Запуск:        ./run.sh   и откройте http://127.0.0.1:8787"
echo "Автозапуск:    ./autostart.sh install"
echo "Папки проектов и прочие настройки: backend/.env (PROJECT_ROOTS, по умолчанию ~/Projects)"
