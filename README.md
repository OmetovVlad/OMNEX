# OMNEX

Веб-интерфейс для Claude Code и Codex CLI: чаты с агентами из браузера или Telegram Mini App,
работа с проектами на своём ПК, git, файлы, задания по расписанию, встроенный браузер для агентов,
несколько аккаунтов и делегирование задач между агентами.

Приложение работает на вашем компьютере и использует установленные на нём CLI и ваши подписки.

> **Платформы.** Сейчас поддерживается **Windows 10/11**. Поддержка macOS и Linux в работе:
> основная часть уже переносима, но запуск, автозапуск, терминал и задания Claude Desktop пока
> рассчитаны на Windows.

## Требования

- Python **3.12+** (рекомендуется 3.13)
- Node.js 20+ и npm
- [Claude Code](https://docs.anthropic.com/en/docs/claude-code) и/или [Codex CLI](https://github.com/openai/codex), выполнен вход
- Git
- Для встроенного браузера: Microsoft Edge или Chrome

## Установка (Windows)

```powershell
git clone https://github.com/OmetovVlad/OMNEX.git
cd OMNEX

# фронтенд
cd frontend
npm ci
npm run build
cd ..

# бэкенд
cd backend
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m playwright install chromium
.venv\Scripts\python.exe -m app.setup   # логин, пароль и 2FA, создаёт backend\.env
```

Затем откройте `backend\.env` и проверьте:

```ini
# папки с вашими проектами, через запятую
PROJECT_ROOTS=C:\Users\you\Projects

# для работы только на этом ПК по http://127.0.0.1:8787
COOKIE_SECURE=false
ALLOWED_ORIGINS=http://127.0.0.1:8787
```

Запуск: `backend\run.bat`, затем откройте <http://127.0.0.1:8787>.

Описание всех настроек — в `backend/.env.example`.

## Доступ снаружи и Telegram

- `EXPOSURE_MODE=quick-tunnel` и `scripts/supervisor.py` поднимают временный адрес Cloudflare
  (нужен установленный `cloudflared`) и присылают новую ссылку в Telegram.
- Для Telegram Mini App создайте своего бота в [@BotFather](https://t.me/BotFather), укажите
  `TELEGRAM_BOT_TOKEN` и свои Telegram ID в `TELEGRAM_ALLOWED_IDS`.
- При доступе из интернета обязательно используйте HTTPS, `COOKIE_SECURE=true` и 2FA (`TOTP_SECRET`).

> ⚠️ Агенты выполняют команды с правами вашей учётной записи. Не открывайте доступ
> посторонним и ограничивайте `PROJECT_ROOTS` нужными папками.

## Документация

- [`backend/CONVERSATIONS.md`](backend/CONVERSATIONS.md) — чаты и история
- [`backend/BROWSER.md`](backend/BROWSER.md) — встроенный браузер для агентов
- [`backend/SUBAGENTS.md`](backend/SUBAGENTS.md) — субагенты
- [`backend/MCP.md`](backend/MCP.md) — MCP-серверы
- [`backend/MARKETPLACE.md`](backend/MARKETPLACE.md) — темы и дополнения
- [`backend/FILES.md`](backend/FILES.md) — файлы

## Лицензия

[GNU AGPL-3.0](LICENSE). Если вы изменяете проект и распространяете его или предоставляете
доступ к нему по сети, вы обязаны открыть исходный код своих изменений под той же лицензией.

OMNEX — независимый проект, он не связан с Anthropic или OpenAI. Claude — товарный знак Anthropic,
Codex — товарный знак OpenAI.
