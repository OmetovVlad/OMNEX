# Виджет Argus

[Argus](https://github.com/Ray-lea/Argus) — открытый диспетчер задач для Windows (AGPL-3.0). Omnex встраивает его как
интеграцию: в «Маркетплейс» → «Аддоны» → «Встроенные интеграции» есть карточка «Argus — нагрузка ПК». Карточка видна, только
если бэкенд Omnex работает на Windows 10 22H2 или новее. Виджет показывает загрузку ПК, где запущен бэкенд, а не
устройства с браузером.

## Что делает интеграция

- **Панель «Argus»** в колонке инструментов: процессор, память, видеокарта, диски, сеть, мини-графики за 2 минуты,
  самые нагруженные программы и подозрения на утечки. Пока панель открыта, данные обновляются раз в 2 секунды.
- **MCP `argus` для Claude и Codex**: только чтение — процессы, нагрузка, история, службы, автозагрузка. Выключается
  в нижней части панели. Codex перезапускает app-server, чтобы подхватить изменение.
- **Запуск Argus в трее** (`argus.exe --hidden`) при старте Omnex, если включено «Запускать Argus вместе с Omnex».

Данные берутся через мост `argus.exe --mcp`. Мост спрашивает запущенный Argus по локальному именованному каналу, а Argus
отвечает только программам того же пользователя Windows без песочницы. Поэтому:

1. Argus должен быть запущен, хотя бы свёрнутым в трей.
2. В Argus один раз включают «Настройки» → «Доступ для ИИ» → «Разрешить доступ ИИ-клиентам». Omnex эту настройку
   не трогает: панель показывает инструкцию и кнопку «Открыть окно Argus».

## Установка Argus

Если Argus нет, панель предлагает два способа. Файлы скачиваются из последнего релиза
`github.com/Ray-lea/Argus` для архитектуры ПК (x64 или ARM64). Хеш проверяется по `digest` из API GitHub или по
`SHA256SUMS.txt`. Релизы Argus не подписаны Authenticode, поэтому без контрольной суммы установка отменяется.

| Способ | Куда | Права |
|---|---|---|
| Только виджет | `backend/data/argus/argus.exe` (портативный) | без администратора |
| Виджет и приложение | установщик NSIS в `Program Files`, меню «Пуск», обновления внутри Argus | окно UAC на самом ПК |

Установленный Argus важнее портативной копии. Его путь Omnex берёт из ключа
`Software\Microsoft\Windows\CurrentVersion\Uninstall\Argus` (HKLM или HKCU) или из `Program Files\Argus`. Портативную копию
обновляют кнопкой «Обновить до …» в панели, когда этот Argus закрыт. Установленный Argus обновляется сам.

## HTTP API

- `GET /api/argus` — состояние: `supported`, `reason`, `enabled`, `mcp`, `autostart`, `app {path, kind, version}`, `running`, `install`.
- `PUT /api/argus` `{ enabled?, mcp?, autostart? }`.
- `POST /api/argus/install` `{ mode: "portable" | "setup" }` — скачивание в фоне; прогресс в `install`.
- `POST /api/argus/launch` `{ window: bool }` — запустить в трее или открыть окно.
- `GET /api/argus/release` — последняя версия на GitHub (кеш 10 минут).
- `GET /api/argus/snapshot?sort=cpu|memory|gpu|disk|network` — `{ state: "ok", overview, top }` или `{ state, message }`.
  Состояния без данных: `disabled`, `missing`, `stopped`, `access_off`, `starting`, `busy`, `updating`, `outdated`, `denied`, `error`.

Настройки лежат в `backend/data/argus/settings.json`. Отключение виджета не удаляет Argus.

## Проверки

```powershell
# Из backend; ARGUS_EXE — необязательная проверка с настоящим мостом (сам Argus не запускается)
$env:ARGUS_EXE = "C:\Program Files\Argus\argus.exe"
.venv\Scripts\python.exe -m unittest scripts.test_argus -v

# Из frontend, при запущенном npm run dev
node scripts/test-argus.mjs
```
