# OMNEX

Веб-интерфейс для Claude Code и Codex CLI: чаты с агентами из браузера или Telegram Mini App,
работа с проектами на своём ПК, git, файлы, задания по расписанию, встроенный браузер для агентов,
несколько аккаунтов и делегирование задач между агентами.

Приложение работает на вашем компьютере и использует установленные на нём CLI и ваши подписки.

Работает на **Windows 10/11, macOS и Linux**.

## Требования

- Python **3.12+** (рекомендуется 3.13)
- Node.js 20+ и npm
- [Claude Code](https://docs.anthropic.com/en/docs/claude-code) и/или [Codex CLI](https://github.com/openai/codex), выполнен вход
- Git
- Для встроенного браузера: Chromium ставится автоматически; для режима с окном — Microsoft Edge или Chrome

## Установка на macOS и Linux

```bash
git clone https://github.com/OmetovVlad/OMNEX.git
cd OMNEX
./install.sh      # venv, зависимости, сборка интерфейса, логин/пароль/2FA
./run.sh          # затем откройте http://127.0.0.1:8787
```

Автозапуск при входе в систему (systemd на Linux, launchd на macOS):

```bash
./autostart.sh install     # включить и запустить
./autostart.sh status
./autostart.sh uninstall
```

Python 3.12+ на macOS: `brew install python@3.13`. На Ubuntu 22.04 и Debian 12 системный Python
слишком старый — поставьте новее через [uv](https://docs.astral.sh/uv/) или pyenv.

## Установка на Windows

```powershell
git clone https://github.com/OmetovVlad/OMNEX.git
cd OMNEX

# интерфейс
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

Запуск: `backendun.bat`, затем откройте <http://127.0.0.1:8787>.

## Настройка

Все настройки — в `backend/.env`, с описанием в `backend/.env.example`. Главное:

```ini
# папки с проектами, через запятую; по умолчанию ~/Projects
PROJECT_ROOTS=~/Projects,~/work
```

После установки приложение доступно только с этого компьютера по <http://127.0.0.1:8787>.

### Отличия между системами

| Возможность | Windows | macOS / Linux |
|---|---|---|
| Веб-терминал | PowerShell | ваша оболочка (`$SHELL`) |
| Встроенный браузер по умолчанию | Edge с окном (`desktop`) | Chromium без окна (`headless`) |
| Задания Claude Desktop | да | пока нет |
| Задания Codex | да | да |

## Доступ снаружи и Telegram

- `EXPOSURE_MODE=quick-tunnel` в `backend/.env`: супервизор (`scripts/supervisor.py`, его же запускает
  `./autostart.sh`) поднимает временный адрес Cloudflare и присылает новую ссылку в Telegram.
  Нужен установленный [`cloudflared`](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/).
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
