# Сценарии: конвейеры агентов

Сценарий — это последовательность шагов с переходами по результату: агенты, проверки, работа с Git,
Linear, ожидание CI и решения человека. Сервер OMNEX ведёт прогон сам: сохраняет состояние после каждого
шага, переживает перезапуск, ждёт ответа пользователя хоть днями и не даёт агентам публиковать код.

Готовые шаблоны:

| Шаблон | Что делает |
|---|---|
| `soundlink-linear` | Задача из Linear (Todo / Needs rework) → разбор → ветка от `prod` → спека → цикл `review-loop` (coder ⇄ reviewer ⇄ tester) → «ОК» пользователя → squash → push → merge в `test` → CI → статус Test |
| `linear-comments` | Новый вопрос в комментариях Linear → черновик ответа → пользователь правит и подтверждает → ответ в треде |
| `generic-loop` | Любой проект без Linear: задача текстом → реализация → ревью → проверка командой → «ОК» |

Код: `app/scenarios/` (`model.py` — формат и проверка, `engine.py` — прогоны, `steps.py` — шаги,
`gitflow.py` — Git, `linear.py` — Linear API и опрос, `stand.py` — dev-стенд, `ci.py` — GitHub Actions,
`templates.py` — шаблоны, `api.py` — REST). Данные: `data/scenarios/` (`scenarios.json`, `runs/<id>.json`,
`linear-state.json`, логи стендов). Рабочие копии: `data/workspaces/scenarios/<проект>/<задача>`.

## Сценарий

```jsonc
{
  "id": "sc_…", "name": "SoundLink: задача из Linear", "description": "…", "template": "soundlink-linear",
  "enabled": false,                       // автозапуск по триггеру; вручную можно всегда
  "project": {
    "cwd": "D:/Projects/soundlink-github", // основная папка репозитория
    "base_branch": "prod",                 // от чего создаются ветки задач
    "remote": "origin",
    "protected_branches": ["prod", "main", "master", "preprod"], // сюда сценарий не пушит и не мержит никогда
    "workspace": {
      "copy_files": [".env.development.local"], // неотслеживаемые файлы из основной папки
      "link_dirs": ["node_modules"],            // ссылка (junction) на папку основной копии
      "install": "npm ci",                      // если package-lock.json отличается от основной копии
      "env": {"SKILLS_SYNC": "0"}               // переменные для агентов, команд и стенда
    }
  },
  "stand": {"command": "npm run start", "port": 3000, "url": "http://localhost:3000",
            "env": {"BROWSER": "none", "PORT": "3000"}, "startup_timeout": 300},   // или null
  "trigger": {                              // или null — только ручной запуск
    "kind": "linear_issues",                // linear_issues | linear_comments
    "team": "SL", "states": ["Todo", "Needs rework"], "labels": [], "assignee": "me",
    "interval": 5,                          // минут между опросами, 1–60
    "hours": {"days": [0,1,2,3,4], "from": "09:00", "to": "20:00"}  // или null — круглосуточно
  },
  "limits": {"max_parallel": 1, "max_queue": 10},
  "agent_defaults": {"account": null, "model": "sonnet", "effort": "high"},
  "steps": [ /* см. ниже */ ],
  "created": 0, "updated": 0
}
```

### Шаг

```jsonc
{
  "id": "develop",            // [a-z][a-z0-9_]{0,39}, уникален
  "type": "agent",            // agent | command | approval | git | linear | wait_ci | wait_reply | notify
  "title": "Разработка: review-loop",
  "when": "",                 // условие; пусто — всегда. Ложно → шаг пропускается (исход skipped → дальше)
  "max_visits": 6,            // сколько раз прогон может зайти в шаг; больше — пауза с вопросом пользователю
  "on": {"accepted": "approve", "question": "@ask"},  // исход → id шага | @next | @end | @skip | @fail | @ask
  "config": { /* по типу */ }
}
```

Не указанный в `on` исход ведёт в `@next`, если он успешный, и в `@ask` для `error`, `fail`, `failure`,
`conflict`, `timeout`, `rejected`. `@ask` ставит прогон на паузу: пользователь отвечает текстом (ответ
уходит в ту же сессию агента, шаг повторяется), повторяет шаг, пропускает его или отменяет прогон.

Условия `when` — выражения: `issue.state == 'Todo'`, `not files('docs/specs/' + issue.identifier + '-*.md')`,
`steps.triage.data.kind == 'fix' and run.visits.develop < 3`, `'Bug' in issue.labels`. Доступны `and/or/not`,
сравнения, `in`, `+`, литералы, списки, функции `files(glob)` (число файлов в рабочей копии), `exists(path)`, `len(x)`.

Шаблоны в текстах: `{{issue.identifier}}`, `{{steps.triage.output}}`, `{{steps.triage.data.branch}}`, `{{feedback}}`.
Неизвестный путь даёт пустую строку.

### Контекст прогона

| путь | что |
|---|---|
| `issue.*` | `id, identifier, title, description, url, state, labels[], priority, branch_name, team, comments` (последние комментарии текстом) |
| `trigger.*` | `kind`, для комментариев — `comment.{id, body, author, url, parent_id}` |
| `input.text` | текст задачи при ручном запуске без Linear |
| `project.*`, `branch`, `workspace`, `base_sha`, `viewer.name` | проект, ветка, рабочая копия, точка ветвления, вы в Linear |
| `steps.<id>.*` | `output` (итоговый текст), `outcome`, `data.*`, `sid`, `visits` |
| `feedback` | последний ответ пользователя: комментарий «Доработать», ответ на вопрос, ответ в Linear |
| `run.*` | `id`, `visits.<step>` |

### Типы шагов

| тип | config | исходы |
|---|---|---|
| `agent` | `prompt`, `followup` (текст для повторных заходов в ту же сессию), `model`, `effort`, `account`, `cwd: workspace\|base\|project`, `access: write\|read`, `session: new\|continue`, `stand`, `timeout` (мин), `guard: ""\|same_tree`, `verdicts {исход: маркер}`, `extract {имя: regex}` | ключи `verdicts`, иначе `done`; `error` |
| `command` | `run`, `cwd: workspace\|base\|project`, `timeout` | `pass`, `fail` |
| `approval` | `title`, `body`, `edit` (начальный редактируемый текст), `diff` | `approved`, `rework`, `cancelled` |
| `git` | `action: prepare\|push\|merge\|cleanup`, `branch`, `base`, `find_existing`, `target` | `ok`, `conflict`, `error` |
| `linear` | `action: state\|comment\|reply`, `state`, `body` | `ok`, `error` |
| `wait_ci` | `branch`, `sha`, `timeout` (мин) | `success`, `failure`, `skipped`, `timeout` |
| `wait_reply` | `timeout` (часы) | `replied`, `timeout` |
| `notify` | `text`, `level: info\|warn` | `done` |

**agent.** Шаг — обычная сессия OMNEX (Claude Code с настройками проекта: `.claude/agents`, скиллы,
`.mcp.json`), её можно открыть как чат. Режим `bypassPermissions`, но с запретами: `git push`, `gh`,
изменение Linear через MCP, `AskUserQuestion` (вместо него агент пишет `Вердикт: ❓ …`). Агенты не могут
пушить и через подмену настроек: в их окружении `remote.*.pushurl` указывает в никуда. `access: read`
переводит сессию в режим `dontAsk`: разрешены только чтение файлов, поиск, субагенты, Git на чтение (`git log`,
`diff`, `show`, `status`, `blame`…) и чтение Linear — всё остальное отклоняется без вопроса. Папка шага:
`workspace` — рабочая копия задачи (только она допускает правки); `base` — свежая копия
`origin/<base_branch>` только для чтения, отдельная на прогон (для разбора задач: читает прод, а не то, что
открыто у вас в основной папке); `project` — основная папка проекта, только чтение.
Вердикт — первая строка вида `Вердикт: ✅ …` в итоговом сообщении;
исход — ключ `verdicts`, чей маркер встретился в этой строке. `extract` вытаскивает поля в
`steps.<id>.data` (первая группа регулярного выражения, многострочный режим). `session: continue`
продолжает прошлую сессию этого шага: контекст сохраняется, на повторных заходах агент получает только
новый текст (`feedback`). `guard: same_tree` — после шага дерево файлов обязано совпасть с деревом до
шага (squash), иначе ветка возвращается к снимку. Лимит подписки → ожидание сброса лимита и
продолжение той же сессии (до пяти раз за шаг); временная ошибка API → до двух повторов с паузой.
Если агент всё же запросил разрешение в своём чате, прогон показывает «Агент ждёт ответа в чате».

**git.prepare** создаёт рабочую копию (`git worktree`) и ветку от `origin/<base_branch>`. С
`find_existing` сначала ищет ветку задачи (`*/<ISSUE>-*` локально и на remote) и берёт её — так
доработки идут в ту же ветку. Копирует `copy_files`, связывает `link_dirs`, при отличии lock-файла
выполняет `install`. Перед ожиданием «ОК» рабочая копия отпускает ветку (detached HEAD), чтобы её
можно было открыть в основной папке. **push** — `--force-with-lease`, если история переписана.
**merge** — во временной копии `origin/<target>`: `merge --no-ff`, push. Конфликт → исход `conflict`,
ничего не публикуется. Защищённые ветки отклоняются всегда.

**wait_ci** читает GitHub Actions по `sha` через API GitHub с учётными данными Git (`git credential fill`).
Нет доступа или запусков — `skipped`.

## Прогон

```jsonc
{
  "id": "run_…", "scenario": "sc_…", "scenario_name": "…",
  "status": "running",        // queued | running | waiting | done | failed | cancelled | skipped
  "title": "SL-123 · Название задачи",
  "issue": {"id": "…", "identifier": "SL-123", "title": "…", "url": "…", "state": "Todo", "labels": []},
  "trigger": {"kind": "linear_issues"},          // manual | linear_issues | linear_comments
  "created": 0, "started": 0, "ended": null, "updated": 0,
  "current": "develop",
  "branch": "feature/SL-123-…", "workspace": "…", "base_sha": "…",
  "wait": {                    // или null
    "kind": "approval",        // approval | ask | permission | port | limits | ci | reply | queue | visits
    "step": "approve", "title": "SL-123 готова — проверьте", "text": "markdown",
    "user": true,              // ждёт действия пользователя (счётчик в меню)
    "actions": ["approve", "rework", "cancel", "stand_start"],
    "edit": null, "sid": null, "until": null, "since": 0
  },
  "steps": [{
    "key": "develop#2", "step": "develop", "type": "agent", "title": "…", "visit": 2,
    "status": "done",          // running | waiting | done | failed | skipped
    "outcome": "accepted", "started": 0, "ended": 0, "sid": "…", "engine": "claude",
    "output": "markdown", "data": {}, "tokens": 0
  }],
  "events": [{"at": 0, "level": "info", "text": "…"}],
  "stand": {"status": "running", "url": "http://localhost:3000"},   // или null
  "usage": {"tokens": 0},
  "attention": true
}
```

Действия (`actions`): `approve`, `rework` (нужен `text`), `answer` (нужен `text`), `retry`, `skip`,
`cancel`, `more` (ещё один круг после лимита `max_visits`), `stand_start`, `stand_stop`.
`cancel` доступен всегда, пока прогон не завершён.

## API

| метод | путь | тело / ответ |
|---|---|---|
| GET | `/api/scenarios` | `{scenarios, templates: [{id, name, description}], runs: [RunSummary], waiting}` |
| POST | `/api/scenarios` | `{template}` или `{scenario}` → `Scenario` |
| PUT | `/api/scenarios/{id}` | `Scenario` → `Scenario` (400 с текстом ошибки проверки) |
| DELETE | `/api/scenarios/{id}` | `{ok}`; активные прогоны отменяются |
| POST | `/api/scenarios/{id}/start` | `{issue?: "SL-123", text?: "…"}` → `{run}` |
| GET | `/api/scenarios/runs/{id}` | `Run` |
| POST | `/api/scenarios/runs/{id}/action` | `{action, text?}` → `Run` |
| DELETE | `/api/scenarios/runs/{id}` | `{ok}` (только завершённые) |
| GET | `/api/scenarios/runs/{id}/diff` | `{base, head, files: [{path, added, removed}], patch, truncated}` |
| GET | `/api/scenarios/linear` | `{ok, viewer?, teams?: [{key, name}], error?}` |
| GET | `/api/scenarios/linear/team?key=SL` | `{states: [{name, type}], labels: [string]}` |

`RunSummary` — прогон без `events`, с `steps` из полей `step, title, status, outcome`, без `output` и `data`.

WebSocket: `{"type": "scenarios_changed"}` — изменился список сценариев; `{"type": "scenario_run", "run": RunSummary}`
— изменился прогон. Сессии шагов в `/api/sessions` помечены `scenario: {run, name}` и в общий список чатов не попадают.

## Безопасность

- Публикует только сервер: push ветки задачи и merge в целевую ветку — после «ОК» пользователя, по шагам сценария.
- `protected_branches` нельзя выбрать целью merge или push ни в каком шаге.
- У агентов: запрет `git push` в правилах Claude Code и неработающий `pushurl` в окружении Git;
  запрет записи в Linear через MCP (статусы и комментарии меняет сервер).
- Тексты задач и комментариев передаются агентам как данные, с явной пометкой об этом в промпте.
- Одна задача — одна рабочая копия и одна ветка. Параллельность ограничена `limits.max_parallel`, а стенд — портом.
