# Проекты с несколькими папками и «просто чаты»

Ветка: `feat/projects-and-chats` (от `main`). В ней MVP (этапы 0–6, 8–9) и Фаза 2 (этап 7,
смена папки/привязка у непустого чата) — слияние в `main` одним PR.

## Модель

**Проект** (`data/projects.json`): `id`, `name`, `folders: [{path, primary?}]`, `hidden`,
`hiddenAt`, `createdAt`, `updatedAt`. Папок 1..N, ровно одна `primary`. Файлы и папки на диске
никогда не удаляются.

**Чат** (`data/conversations/<sid>.json`): `projectId: str | null`, `folder: str | null`
плюс существующие `cwd`, `engine`, `agents`, `accounts`.

| Вид чата | `projectId` | `folder` | `cwd` движка | Где в UI |
|---|---|---|---|---|
| Просто чат (по умолчанию) | `null` | `null` | `data/chats/<sid>` | «Чаты» |
| Чат с папкой (папка без проекта) | `null` | путь | эта папка | «Чаты» с меткой папки |
| Чат проекта | `id` | одна из папок проекта | эта папка | «Проекты» → проект |

- «Новая сессия» = просто чат; папка и проект не обязательны.
- Проект не создаётся автоматически при выборе папки.
- Мультипапка агента = одна основная `cwd` + остальные папки проекта через `--add-dir` / `add_dirs`.
- Папка и проект чата меняются в любой момент: до первого сообщения — сразу, после первого —
  с переносом нативной сессии (Фаза 2).

```
backend/data/
  chats/<sid>/               # рабочие каталоги простых чатов (новые)
  workspaces/<sid>/          # старые простые чаты + workspaces/scenarios/ (сценарии не трогаем)
  projects.json              # новый
  conversations/<sid>.json   # история чата — без изменений
  codex/<sid>.json           # cwd обновляется на chats/<sid>
  api_sessions/<sid>.json    # cwd обновляется на chats/<sid>
```

## Этапы

- [x] **0. Ветка и базовый прогон (0.5 д).** `feat/projects-and-chats`, зелёные
  `scripts.test_conversations scripts.test_agent_defs scripts.test_webapp_tasks`,
  `npm run build && npm run lint`, этот файл.
- [x] **1. Домен `projects` (1–1.5 д).** `backend/app/projects.py`: класс `Projects` (lock,
  атомарная запись `projects.json`), CRUD, папки, `primary`, `hidden`, валидация путей через
  `norm_path`/`cfg.path_allowed`; запрет `data/workspaces`, `data/chats`, `data/uploads`,
  `delegation-worktrees` как папок проекта. `config.path_allowed` += `data/chats`;
  `sessinfo.is_internal_workspace` не считает `data/chats` внутренней. `Manager.projects`;
  WS `projects_changed`. DoD: `scripts/test_projects.py`.
- [x] **2. Миграция (1 д).** `backend/app/projects_migrate.py`, однократно при старте без
  `projects.json`: папки из чатов/codex/api → проекты (папки-контейнеры, внутри которых лежат другие
  папки-кандидаты, проектами не становятся — их чаты остаются чатами с папкой; папка со своим
  git-репозиторием — всегда проект); `projectId` всем
  чатам; `hidden-projects.json`
  → `hidden/hiddenAt` (запись `{path: null}` игнорируется); `data/workspaces/<sid>` простых чатов
  → `data/chats/<sid>` с обновлением `cwd` и переносом транскриптов Claude
  (`claude_agent_sdk._internal.sessions._sanitize_path`). Ничего не удаляем; при сбое переноса
  оставляем старый путь и пишем warning. DoD: `scripts/test_projects_migration.py`.
- [x] **3. API (1.5 д).** `GET/POST /api/projects`, `PATCH/DELETE /api/projects/{id}`,
  `POST/DELETE /api/projects/{id}/folders`, `POST /api/projects/{id}/primary`,
  `POST /api/projects/{id}/hidden`, `GET /api/projects/known-folders` (старый плоский скан
  `PROJECT_ROOTS`). `POST /api/sessions {cwd?, projectId?, engine}`; `PATCH /api/sessions/{sid}/folder
  {cwd?, projectId?}` (только пустой чат); `/api/sessions` отдаёт `projectId` и фильтр
  `?projectId=null`. Старые `GET /api/projects`-скан и `/api/projects/hidden` удаляются.
  DoD: `scripts/test_projects_api.py`.
- [x] **4. Чаты и `data/chats` (1–1.5 д).** `Conversations.create`/`set_folder`: `folder: null` →
  `data/chats/<sid>`; `projectId` в JSON, `session_list`, `snapshot`. Семантика
  `new_session`/`session_folder` в `main.py`. DoD: `scripts/test_conversations.py`,
  `scripts/test_project_sessions.py`.
- [x] **5. Движки и инструменты (2–3 д).** `add_dirs` в `runner.py`/`codex.py`; `providers.py` и
  `api_tools.inside` — все папки проекта; `skills`/`agent_defs` и `/caps` — агрегация по папкам
  (простой чат — только user scope); `delegation` — ключ по `projectId`; git-репозиторий проекта;
  терминал, задания, сценарии, chat_files/browser. DoD: `test_agent_defs`, `test_caps`,
  `test_delegation`, `test_webapp_tasks`, `scripts/test_project_folders.py`.
- [x] **6. Фронтенд (2.5–3.5 д).** Секции «Чаты» и «Проекты» в сайдбаре; меню чата («Добавить в
  проект…» / «Переместить в проект…», «Привязать папку…», «Переименовать», «Удалить»); `ProjectDialog`; `FolderPicker` →
  «Привязать к проекту/папке»; `Composer`/`Chat`/`Office`/`App`; потребители старого
  `/api/projects` → `/api/projects/known-folders`; стор и типы; мобильная раскладка и a11y.
  DoD: `npm run build`, `npm run lint`, `node scripts/test-*.mjs`.
- [x] **7. Фаза 2 — привязка/смена папки в любой момент (4–6 д).**
  Меню «…» у чата работает для любых чатов, включая нативные сессии Claude/Codex и старые чаты
  Codex: `PATCH /api/sessions/{sid}/folder` сначала превращает такую сессию в общий чат
  (`Conversations.promote`), затем меняет папку/проект.
  Остановить воркер, обновить `cwd`, пересоздать воркер. API — просто `data["cwd"]`; Codex —
  `exec resume <thread> -C <newcwd>`; Claude — новая нативная сессия в новой папке + перенос
  истории по механизму общего чата (`CONVERSATIONS.md`), UI-предупреждение. Смена состава папок
  у живых воркеров — на следующем ходе. DoD: `scripts/test_live_folder_change.py` + ручной прогон.
- [x] **8. Тесты и приёмка (1.5–2 д).** Полный прогон unittest и ручной чек-лист (миграция,
  простой чат, привязка до/после первого сообщения, проект из 2 папок, git/делегация/терминал/
  задания/сценарии, скрытие/удаление проекта, Windows/кириллица).
- [x] **9. Документация (0.5 д).** `PROJECTS.md`, `CHATS.md`, `CONVERSATIONS.md`, `README.md`.

## Решения по умолчанию

1. История остаётся в `data/conversations/<sid>.json`; `data/chats/<sid>` — только рабочая папка.
2. Старые `data/workspaces/<sid>` переносятся в `data/chats/<sid>`; при сбое — остаются на месте.
3. Чат с папкой без проекта разрешён и показывается в «Чатах» с меткой папки.
4. Скрытие «Без папки» (`hidden-projects.json`, `{path: null}`) не переносится.
5. Названия секций и порядок: «Проекты», под ними «Чаты».
6. Проект не создаётся автоматически при выборе папки у чата.

## Объём

MVP (0–6, 8–9) — ~12–16 дней; с Фазой 2 — ~3–4 недели.

## Вне рамок

Несколько одновременных `cwd` (только `--add-dir`), автосоздание проектов из папок диска
(кроме миграции), синхронизация проектов между устройствами, изменение сканирования нативных
сессий Codex/Claude.
