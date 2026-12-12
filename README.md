<p align="center">
  <img src="docs/images/banner.jpg" alt="OMNEX — ваши агенты Claude Code и Codex в браузере и в Telegram" width="100%">
</p>

<p align="center">
  <a href="LICENSE"><img alt="Лицензия AGPL-3.0" src="https://img.shields.io/badge/license-AGPL--3.0-8b5cf6?style=flat-square"></a>
  <img alt="Windows, macOS, Linux" src="https://img.shields.io/badge/Windows%20%7C%20macOS%20%7C%20Linux-3b5bff?style=flat-square">
  <img alt="Python 3.12+" src="https://img.shields.io/badge/Python-3.12%2B-22d3ee?style=flat-square&logo=python&logoColor=white">
  <img alt="Claude Code" src="https://img.shields.io/badge/Claude%20Code-supported-d97757?style=flat-square">
  <img alt="Codex" src="https://img.shields.io/badge/Codex-supported-10a37f?style=flat-square">
  <img alt="Telegram Mini App" src="https://img.shields.io/badge/Telegram-Mini%20App-26a5e4?style=flat-square&logo=telegram&logoColor=white">
</p>

<p align="center">
  <a href="#возможности">Возможности</a> ·
  <a href="#скриншоты">Скриншоты</a> ·
  <a href="#установка">Установка</a> ·
  <a href="#как-это-устроено">Как это устроено</a> ·
  <a href="#безопасность">Безопасность</a>
</p>

**OMNEX** — веб-интерфейс для **Claude Code** и **Codex CLI**. Агенты работают на вашем компьютере, с вашими
проектами и подписками, а управлять ими можно откуда угодно: из браузера или прямо из Telegram.
Установка — один запуск: установщик сам ставит всё нужное и подключает ваш домен и бота.

<p align="center">
  <img src="docs/images/screen-chat.png" alt="Чат с агентом: план, правки файлов с diff, запуск тестов и итог" width="100%">
</p>

## Возможности

<table>
<tr>
<td width="50%" valign="top">

**💬 Claude Code и Codex в одном окне**<br>
Чаты по проектам, план агента, правки файлов с diff, вывод команд. Можно сменить агента посреди чата —
история сохранится.

</td>
<td width="50%" valign="top">

**📱 Telegram Mini App**<br>
Тот же интерфейс в Telegram: поставили задачу с телефона, получили результат. Вход по аккаунту Telegram,
без пароля.

</td>
</tr>
<tr>
<td valign="top">

**🌿 Git и файлы рядом с чатом**<br>
Изменения, ветки, история, коммит в один клик; полноценный Git-клиент в окне в духе Fork — граф веток,
подготовка к коммиту по блокам и строкам, merge, rebase, cherry-pick, теги и stash; проводник с предпросмотром
файлов — без переключения в редактор.

</td>
<td valign="top">

**🏢 Офис агентов**<br>
Все агенты всех аккаунтов в одном пиксельном офисе: кто работает, кто ждёт вас, чем занят прямо сейчас.

</td>
</tr>
<tr>
<td valign="top">

**🌐 Браузер для агентов**<br>
Агенты открывают сайты, заполняют формы и загружают файлы во встроенном браузере, а вы смотрите
трансляцию и можете перехватить управление.

</td>
<td valign="top">

**⏰ Задания по расписанию**<br>
Утренний отчёт, проверка зависимостей, ночной бэкап — агент запускается сам по расписанию,
результат виден в истории запусков.

</td>
</tr>
<tr>
<td valign="top">

**👥 Несколько аккаунтов и субагенты**<br>
Рабочий и личный аккаунты Claude, команда в Codex, API-провайдеры. Агенты могут делегировать задачи
друг другу.

</td>
<td valign="top">

**🧩 Скиллы, MCP и маркетплейс**<br>
Свои навыки и MCP-серверы для агентов, темы и дополнения интерфейса. Веб-терминал — для тех,
кому нужна консоль.

</td>
</tr>
<tr>
<td colspan="2" valign="top">

**🔁 Сценарии: конвейеры агентов**<br>
Задача из Linear → разбор → ветка → реализация, ревью и тестирование агентами по кругу → ваше «ОК» →
публикация, слияние в тестовую ветку, CI и смена статуса. Шаги, переходы и проверки настраиваются в редакторе;
прогон переживает перезапуск сервера, а код публикует только сервер после вашего подтверждения
([подробнее](backend/SCENARIOS.md)).

</td>
</tr>
</table>

## Скриншоты

<table>
<tr>
<td width="50%"><img src="docs/images/screen-git.png" alt="Панель git рядом с чатом: изменения и diff"><br><sub><b>Git рядом с чатом</b> — что изменил агент, видно сразу</sub></td>
<td width="50%"><img src="docs/images/screen-office.png" alt="Офис агентов"><br><sub><b>Офис агентов</b> — кто чем занят по всем аккаунтам</sub></td>
</tr>
</table>

<p align="center">
  <img src="docs/images/phone-chat.png" alt="OMNEX на телефоне: ответ агента" width="32%">
  &nbsp;
  <img src="docs/images/phone-diff.png" alt="OMNEX на телефоне: правки и тесты" width="32%">
</p>
<p align="center"><sub>На телефоне и в Telegram — тот же интерфейс</sub></p>

> Скриншоты сняты на демо-данных: `backend/scripts/demo_server.py` и `backend/scripts/readme_shots.py`.

## Установка

Установщик сам ставит всё, чего не хватает, и по шагам задаёт вопросы. Нужно только скачать проект
(кнопка **Code → Download ZIP** или `git clone`) и запустить установку.

**Windows 10/11** — двойной щелчок по `install.cmd`.

**macOS и Linux:**

```bash
git clone https://github.com/OmetovVlad/OMNEX.git
cd OMNEX
./install.sh
```

<details>
<summary><b>Что делает установщик</b></summary>

1. Проверяет и ставит недостающее: Python 3.12+, Node.js 20+, Git — через winget, Homebrew, apt, dnf,
   pacman или zypper. Может попросить пароль администратора или sudo.
2. Собирает интерфейс и ставит браузер для агентов.
3. Ставит Claude Code и/или Codex и помогает войти в аккаунт.
4. Создаёт логин и пароль для входа в OMNEX, по желанию — двухфакторную защиту (код из приложения на телефоне).
5. Предлагает открыть весь компьютер или выбрать отдельные папки. При выборе папок учитывает локальную историю Claude Code и Codex.
6. Настраивает доступ из интернета — один из вариантов:
   - **только этот компьютер** — `http://127.0.0.1:8787`;
   - **свой домен через свой VPS** — установщик сам заходит на сервер по SSH, ставит nginx и сертификат
     Let's Encrypt и поднимает защищённый SSH-туннель с компьютера. Нужны VPS на Ubuntu/Debian и домен,
     A-запись которого указывает на IP сервера. Порты 80/443 на сервере не должны быть заняты другими программами;
   - **свой домен через Cloudflare Tunnel** — без VPS, домен должен быть подключён к Cloudflare;
   - **временный адрес Cloudflare** — без домена, адрес меняется при каждом перезапуске.
7. Подключает Telegram-бота: проверяет токен, сам определяет ваш Telegram ID, когда вы нажимаете
   «Запустить» у бота, и добавляет в меню бота кнопку OMNEX.
8. Включает автозапуск при входе в систему и запускает OMNEX.

Повторный запуск установщика ничего не ломает: можно перенастроить любой шаг. Отдельные шаги:
`backend/.venv/bin/python -m app.wizard --only publish,telegram` (на Windows — `backend\.venv\Scripts\python.exe`).

</details>

<details>
<summary><b>Запуск вручную и автозапуск</b></summary>

- Windows: `backend\run.bat`, macOS/Linux: `./run.sh`. Если в мастере выбран временный адрес Cloudflare,
  при запуске создаётся новый туннель. Когда адрес отвечает, кнопка «OMNEX» в Telegram открывает новый адрес.
- Супервизор с туннелем и перезапуском при сбоях: `python scripts/supervisor.py` из папки `backend`.
- Автозапуск на macOS/Linux: `./autostart.sh install | status | uninstall` (systemd или launchd);
  на Windows установщик добавляет ярлык в папку «Автозагрузка».

</details>

<details>
<summary><b>Настройка</b></summary>

Все настройки — в `backend/.env`, с описанием в `backend/.env.example`. Главное:

```ini
# папки с проектами, через запятую; по умолчанию ~/Projects
PROJECT_ROOTS=~/Projects,~/work
# local | ssh-tunnel | cloudflare | quick-tunnel | external
EXPOSURE_MODE=local
```

Для доступа ко всем дискам выберите **Весь компьютер** на шаге доступа к файлам
или укажите `PROJECT_ROOTS=*` в `backend/.env` и перезапустите OMNEX.
Проводник покажет подключённые тома и папки, доступные вашей учётной записи.

| Возможность | Windows | macOS / Linux |
|---|---|---|
| Веб-терминал | PowerShell | ваша оболочка (`$SHELL`) |
| Встроенный браузер по умолчанию | Edge с окном (`desktop`) | Chromium без окна (`headless`) |
| Задания по расписанию (Claude и Codex) | да | да |

</details>

### Существующие чаты и проекты

После запуска OMNEX показывает локальные чаты Claude Code и активные чаты Codex из доступных папок.
Диалоги сгруппированы по проектам в левой панели. Откройте чат, чтобы посмотреть переписку или продолжить её.

Если папку пропустили при установке, заново запустите шаги выбора проектов и запуска.
Из папки `backend` выполните `.venv/bin/python -m app.wizard --only projects,start` на macOS и Linux
или `.\.venv\Scripts\python.exe -m app.wizard --only projects,start` в PowerShell.

## Обновление OMNEX

Каждый новый коммит в ветке `main` доступен как обновление. OMNEX проверяет GitHub раз в час
и при открытии приложения, если с последней проверки прошло больше 15 минут.

Нажмите **Подробнее** в уведомлении о новой версии или откройте **Обновление OMNEX** в меню настроек.
Там можно проверить наличие обновления, посмотреть список изменений и нажать **Обновить**.
После установки OMNEX сам перезагрузит страницу в браузере или Telegram. Чаты, черновики
и настройки сохранятся.

Если агенты ещё работают, дождитесь их завершения. При установке из архива первое обновление
добавит в папку OMNEX Git-репозиторий. Чтобы отключить автоматическую проверку, задайте
`UPDATE_CHECK=false` в `backend/.env`.

## Как это устроено

```mermaid
flowchart LR
    U["🧑‍💻 Браузер<br>или Telegram"] -->|HTTPS| D["Ваш домен<br>VPS + nginx или Cloudflare"]
    D -->|защищённый туннель| O["OMNEX<br>на вашем компьютере"]
    O --> C["Claude Code"]
    O --> X["Codex CLI"]
    C --> P[("Ваши проекты")]
    X --> P
```

Агенты запускаются на вашем компьютере: файлы, ключи и подписки никуда не передаются. Сервер или
Cloudflare только пробрасывают защищённое соединение до OMNEX.

## Безопасность

- При доступе из интернета включайте двухфакторную защиту: установщик это предложит.
- SSH-ключ туннеля на VPS ограничен: им можно только открыть один порт на `127.0.0.1` сервера,
  без входа в оболочку. Пароль от VPS используется только во время установки и нигде не сохраняется.
- Токен бота, пароль и ключи хранятся в `backend/.env` и `backend/data/` — не публикуйте эти файлы.

> [!WARNING]
> Агенты выполняют команды с правами вашей учётной записи. Не открывайте доступ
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

<sub>OMNEX — независимый проект, он не связан с Anthropic или OpenAI. Claude — товарный знак Anthropic,
Codex — товарный знак OpenAI. Фон баннера сгенерирован в ChatGPT.</sub>
