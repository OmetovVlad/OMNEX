# Аддоны Omnex v2: панели, сеть, MCP

Аддон v2 — это репозиторий GitHub с топиком `omnex-addon` и файлом `omnex.json` (`schema_version: 2`). Кроме текстовых шаблонов он может:

- показать **свою панель** в правой колонке инструментов (одна HTML-страница из репозитория);
- ходить в **сетевые API**, объявленные в манифесте, через сервер Omnex — ключи подставляет сервер, код аддона их не видит;
- подключить **MCP-серверы** к агентам Claude и Codex, с теми же ключами;
- хранить **небольшие настройки** (до 64 КиБ JSON) на сервере.

Установка фиксирует конкретный коммит. Обновление — только вручную, после просмотра разрешений.

## Манифест

```json
{
  "schema_version": 2,
  "type": "addon",
  "name": "Linear",
  "description": "Задачи Linear прямо в Omnex.",
  "version": "1.0.0",
  "settings": [
    { "key": "api_key", "label": "Personal API key", "secret": true, "required": true,
      "placeholder": "lin_api_…", "help": "Linear → Settings → Security & access → Personal API keys",
      "link": "https://linear.app/settings/account/security" }
  ],
  "network": [
    { "origin": "https://api.linear.app", "headers": { "Authorization": "{{api_key}}" } }
  ],
  "mcp": [
    { "name": "linear", "url": "https://mcp.linear.app/mcp", "headers": { "Authorization": "Bearer {{api_key}}" } }
  ],
  "panel": { "title": "Linear", "entry": "dist/index.html", "icon": "icon.svg", "images": ["https://public.linear.app"] },
  "actions": [ { "label": "…", "text": "…" } ]
}
```

| Поле | Ограничения |
|---|---|
| `settings[]` | до 8. `key`: `[a-z][a-z0-9_]{0,31}`. `secret: true` — значение только записывается, наружу не отдаётся. `label` ≤ 60, `help` ≤ 200, `placeholder` ≤ 80, `link` — https. |
| `network[]` | до 4. `origin` — `https://хост[:порт]` без пути. `headers` — до 4 заголовков, значения могут содержать `{{key}}` из `settings`. Перенаправления не выполняются. |
| `mcp[]` | до 2. `name`: `[a-z][a-z0-9_-]{0,31}`, кроме `webapp_*`. `url` — https. `headers` как в `network`. Подключается, только когда заполнены все обязательные настройки и пользователь не выключил MCP для аддона. |
| `panel` | `entry` — путь к HTML в репозитории, до 4 МиБ, всё (JS, CSS) встроено в файл. `icon` — SVG до 16 КиБ, рисуется маской цветом темы. `images` — до 4 https-источников картинок. `title` ≤ 40. |
| `actions[]` | 0–8 текстовых шаблонов, как в v1. |

Аддон должен объявить хотя бы одно из `panel`, `mcp`, `actions`.

## Песочница панели

Панель грузится через `srcdoc` в `<iframe sandbox="allow-scripts allow-forms allow-popups allow-popups-to-escape-sandbox" allow="clipboard-write">` с непрозрачным origin. Сервер вставляет первым элементом документа `<meta http-equiv="Content-Security-Policy">`:

```
default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline';
img-src data: blob: <panel.images>; font-src data:; media-src data: blob:;
connect-src 'none'; form-action 'none'; base-uri 'none'
```

Следствия: `fetch`, WebSocket, `localStorage`, cookie внутри панели недоступны — всё через мост ниже. Не вставляйте недоверенный HTML через `innerHTML`: inline-обработчики событий разрешены CSP. Шрифты — только системные или встроенные `data:`.

## Мост (postMessage)

Панель отправляет родителю (`window.parent.postMessage(msg, '*')`):

```ts
{ type: 'omnex:request', id: string, method: string, params?: unknown }
```

Ответ:

```ts
{ type: 'omnex:response', id: string, ok: true, result: unknown }
{ type: 'omnex:response', id: string, ok: false, error: { code: string, message: string } }
```

События от хоста:

```ts
{ type: 'omnex:event', event: 'context' | 'theme' | 'settings' | 'visibility', data: unknown }
```

Первым запросом вызовите `init`.

### Методы

| Метод | Параметры | Результат |
|---|---|---|
| `init` | — | `{ api: 1, addon: { repo, name, version }, theme: Theme, context: Context, settings: Settings }` |
| `fetch` | `{ url, method?, headers?, body?: string, as?: 'text' \| 'base64' }` | `{ status, headers: Record<string,string>, body: string }`. Только `origin` из `network`. Тело запроса ≤ 1 МиБ, ответа ≤ 8 МиБ, таймаут 30 с. Ошибки: `forbidden_origin`, `not_configured`, `network`. |
| `storage.get` | — | `Record<string, unknown>` |
| `storage.set` | `{ data: Record<string, unknown> }` | `{}`. Заменяет всё хранилище, ≤ 64 КиБ JSON. |
| `composer.insert` | `{ text }` | `{}`. Дописывает текст в поле ввода открытого чата. Ошибка `no_chat`, если чат не открыт. |
| `chat.start` | `{ prompt, cwd?: string \| null, engine?: 'claude' \| 'codex', send?: boolean }` | `{ chatId }`. Новый чат; `send: false` — только черновик. По умолчанию `cwd` — папка открытого чата. |
| `settings.open` | — | `{}`. Окно настроек аддона в Omnex (ключи вводятся там, не в панели). |
| `toast` | `{ text }` | `{}` |
| `open` | `{ url }` | `{}`. Открывает http(s)-ссылку в новой вкладке. |
| `clipboard.write` | `{ text }` | `{}` |
| `panel.close` | — | `{}` |

```ts
type Theme = {
  mode: 'light' | 'dark'
  colors: Record<'bg' | 'side' | 'surface' | 'surface2' | 'line' | 'fg' | 'muted' | 'faint' | 'accent'
    | 'accent-hi' | 'on-accent' | 'ok' | 'bad' | 'warn' | 'info', string>   // #rrggbb
  fonts: { sans: string, mono: string }
}
type Context = {
  chat: { id: string, title: string, cwd: string | null, engine: string, running: boolean } | null
  projects: { cwd: string, name: string }[]   // недавние проекты, до 10
  mobile: boolean
}
type Settings = {
  configured: boolean                 // заполнены все required
  values: Record<string, string>      // только несекретные
  secrets: Record<string, boolean>    // задан ли секрет
  mcp: boolean                        // MCP аддона включён для агентов
}
```

События `context`, `theme`, `settings` приходят с теми же типами при изменении; `visibility` — `{ visible: boolean }`.

## HTTP API сервера (для интерфейса Omnex)

- `GET /api/addons` — установленные аддоны v2 с состоянием настроек.
- `POST /api/addons` `{ repo, commit }` — установить или обновить до просмотренного коммита.
- `DELETE /api/addons/{owner}/{name}`
- `PUT /api/addons/{owner}/{name}/settings` `{ values: { key: string | null }, mcp?: boolean }` — `null` стирает значение.
- `GET /api/addons/{owner}/{name}/panel` — `{ html }`: HTML панели с уже вставленной CSP. Иконка приходит в списке аддонов как `data:`-URL.
- `POST /api/addons/{owner}/{name}/fetch` — прокси для метода `fetch`.
- `GET|PUT /api/addons/{owner}/{name}/storage`
