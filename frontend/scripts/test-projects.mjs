// Проекты и чаты в левой панели: секции «Проекты»/«Чаты», привязка чата к проекту и папке,
// создание и изменение проекта, новая сессия в проекте. Офлайн: API и WebSocket замоканы.
// Usage: start `npx vite --port 5199 --strictPort`, then `TEST_ORIGIN=http://127.0.0.1:5199 node scripts/test-projects.mjs`.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const origin = process.env.TEST_ORIGIN || 'http://127.0.0.1:5199'
const browser = await chromium.launch({ channel: process.env.TEST_CHANNEL || 'msedge', headless: true })
const page = await browser.newPage({ viewport: { width: 1280, height: 900 } })
page.setDefaultTimeout(5000)
const errors = []
page.on('pageerror', (error) => errors.push(error.message))

const A1 = 'D:/Projects/Alpha'
const A2 = 'D:/Projects/AlphaDocs'
const B1 = 'D:/Projects/Beta'
const NOTES = 'D:/Projects/Notes'
const GAMMA = 'D:/Projects/Gamma'
const DELTA = 'D:/Projects/Delta'
const OMEGA = 'D:/Projects/Omega'
const old = Date.now() - 60_000
let seq = 0
const chat = (id, title, folder, projectId) => ({
  id, title, cwd: folder || `C:/omnex/data/chats/${id}`, folder, projectId, engine: 'claude', unified: true,
  engines: ['claude'], updated: old, created: old, branch: null,
  accounts: { claude: 'c1', codex: null, api: null }, profile: 'c1', running: false,
})
const accounts = [
  { id: 'c1', engine: 'claude', name: 'Аккаунт', email: null, kind: 'system', status: 'ok', isDefault: true },
  { id: 'a1', engine: 'api', name: 'OpenRouter', email: null, kind: 'api', status: 'ok', isDefault: false,
    base_url: 'https://openrouter.ai/api/v1', models: [] },
]
const defaultAccount = { claude: 'c1', codex: null, api: null }
// Нативная сессия из импорта: общий чат ещё не создан (unified: false), папка не из проекта.
const imported = { ...chat('c5', 'Старый чат', 'C:/omnex/data/imported-workspaces/SDE-Obsidian', null), engine: 'codex', engines: ['codex'], unified: false }
const sessions = [
  { ...chat('c1', 'Работа в доп. папке', A2, 'alpha'), hasMessages: true },
  chat('c2', 'Заметки в папке', NOTES, null),
  chat('c3', 'Просто чат', null, null),
  chat('c4', 'Чат Beta', B1, 'beta'),
  imported,
]
const projects = [
  { id: 'alpha', name: 'Alpha', folders: [{ path: A1, primary: true }, { path: A2, primary: false }], hidden: false, hiddenAt: null, createdAt: 1, updatedAt: 1 },
  { id: 'beta', name: 'Beta', folders: [{ path: B1, primary: true }], hidden: false, hiddenAt: null, createdAt: 1, updatedAt: 1 },
]
const project = (id) => projects.find((item) => item.id === id)
const primaryOf = (item) => (item.folders.find((folder) => folder.primary) || item.folders[0]).path
const calls = []
const record = (name, body) => calls.push({ call: name, ...body })
const newProject = (name, folders) => {
  const paths = folders.filter(Boolean)
  return {
    id: `p${++seq}`, name: name || paths[0].split('/').pop(),
    folders: paths.map((path, index) => ({ path, primary: index === 0 })),
    hidden: false, hiddenAt: null, createdAt: Date.now(), updatedAt: Date.now(),
  }
}
const snapshot = (session) => ({
  type: 'snapshot', sid: session.id, cwd: session.cwd, folder: session.folder, projectId: session.projectId ?? null,
  engine: session.engine, unified: true, accounts: session.accounts, seq: 0,
  items: session.hasMessages ? [{ kind: 'text', id: 'answer', text: 'Ответ ассистента' }] : [],
  prefs: { model: null, mode: 'default', effort: null }, state: { running: false, queued: 0, model: null, started: null },
})
let socket

await page.route('**/api/**', async (route) => {
  const request = route.request()
  const url = new URL(request.url())
  const path = url.pathname
  const method = request.method()
  const body = request.postData() ? request.postDataJSON() : undefined
  if (path === '/api/ui-prefs' && method === 'PATCH') return route.fulfill({ json: { ok: true } })
  // --- проекты ---
  if (path === '/api/projects' && method === 'POST') {
    const created = newProject(body.name, body.folders)
    projects.push(created)
    record('createProject', body)
    return route.fulfill({ json: created })
  }
  const folderEdit = path.match(/^\/api\/projects\/([^/]+)\/(folders|primary|hidden)$/)
  if (folderEdit) {
    const item = project(folderEdit[1])
    if (folderEdit[2] === 'folders' && method === 'POST') {
      item.folders.push({ path: body.path, primary: false })
      record('addFolder', body)
    } else if (folderEdit[2] === 'folders' && method === 'DELETE') {
      item.folders = item.folders.filter((folder) => folder.path !== url.searchParams.get('path'))
      record('removeFolder', { path: url.searchParams.get('path') })
    } else if (folderEdit[2] === 'primary') {
      for (const folder of item.folders) folder.primary = folder.path === body.path
      record('setPrimary', body)
    } else if (folderEdit[2] === 'hidden') {
      item.hidden = !!body.hidden
      item.hiddenAt = item.hidden ? (body.at ?? Date.now()) : null
      record('hidden', body)
    }
    item.updatedAt = Date.now()
    return route.fulfill({ json: item })
  }
  const projectEdit = path.match(/^\/api\/projects\/([^/]+)$/)
  if (projectEdit && method === 'PATCH') {
    const item = project(projectEdit[1])
    item.name = body.name
    record('renameProject', body)
    return route.fulfill({ json: item })
  }
  // --- сессии ---
  if (path === '/api/sessions' && method === 'POST') {
    const projectItem = body.projectId ? project(body.projectId) : null
    const folder = body.cwd || (projectItem ? primaryOf(projectItem) : null)
    const created = { ...chat(`s${++seq}`, 'Новый чат', folder, body.projectId || null), engine: body.engine || 'claude', updated: Date.now(),
      accounts: { claude: 'c1', codex: null, api: body.engine === 'api' ? 'a1' : null } }
    sessions.unshift(created)
    record('createSession', body)
    return route.fulfill({ json: { id: created.id, cwd: created.cwd, folder: created.folder, projectId: created.projectId, accounts: created.accounts, profile: 'c1', engine: created.engine } })
  }
  const bind = path.match(/^\/api\/sessions\/([^/]+)\/folder$/)
  if (bind && method === 'PATCH') {
    const session = sessions.find((item) => item.id === bind[1])
    const projectItem = body.projectId ? project(body.projectId) : null
    const folder = 'cwd' in body ? (body.cwd || null) : session.folder
    session.folder = folder
    session.cwd = folder || `C:/omnex/data/chats/${session.id}`
    session.projectId = projectItem ? projectItem.id : null
    record('bindSession', { id: session.id, ...body })
    return route.fulfill({ json: snapshot(session) })
  }
  if (path === '/api/accounts/default' && method === 'POST') {
    defaultAccount[body.engine] = body.id
    for (const account of accounts) if (account.engine === body.engine) account.isDefault = account.id === body.id
    record('defaultAccount', body)
    return route.fulfill({ json: { accounts, defaultAccount } })
  }
  // --- проводник: разрешённые папки и содержимое каталогов ---
  if (path === '/api/fs/roots') {
    return route.fulfill({ json: { drives: [], places: [
      { name: 'Gamma', path: GAMMA }, { name: 'Delta', path: DELTA }, { name: 'Alpha', path: A1 }, { name: 'Omega', path: OMEGA },
    ] } })
  }
  if (path === '/api/fs/list') {
    const target = url.searchParams.get('path') || ''
    const entries = {
      [A1]: [{ name: 'Delta', path: DELTA, dir: true, size: 0, mtime: 0, hidden: false }],
      [GAMMA]: [], [DELTA]: [], [OMEGA]: [], [A2]: [], [B1]: [], [NOTES]: [],
    }[target] || []
    return route.fulfill({ json: { path: target, parent: null, entries, truncated: false, hidden_count: 0 } })
  }
  const data = {
    '/api/auth/me': { authenticated: true, totp: false },
    '/api/meta': { models: [], efforts: [], modes: [], roots: ['D:/Projects'], default_model: null, default_mode: 'default' },
    '/api/projects': projects,
    '/api/projects/known-folders': [{ path: GAMMA, name: 'Gamma', root: false }, { path: DELTA, name: 'Delta', root: false }],
    '/api/addons': [],
    '/api/argus': { supported: false },
    '/api/scenarios': { scenarios: [], templates: [], runs: [] },
    '/api/activity': { agents: [], feed: [] },
    '/api/accounts': { accounts, defaultAccount },
    '/api/sessions': sessions,
    '/api/jobs': { tasks: [], status: { state: 'idle' }, found: true },
    '/api/limits/codex': { limits: null }, '/api/limits/claude/resets': { resets: null },
  }[path]
  assert.notEqual(data, undefined, `Unexpected API request: ${method} ${path}`)
  return route.fulfill({ json: data })
})
await page.routeWebSocket('**/api/ws', (ws) => {
  socket = ws
  ws.onMessage((raw) => {
    const message = JSON.parse(String(raw))
    if (message.op !== 'subscribe') return
    const session = sessions.find((item) => item.id === message.sid) || chat(message.sid, 'Новый чат', null, null)
    ws.send(JSON.stringify(snapshot(session)))
  })
  ws.send(JSON.stringify({ type: 'hello', running: [] }))
})

try {
  await page.goto(`${origin}/?projects-test=1`)
  const nav = page.getByRole('navigation', { name: 'Чаты и проекты' })
  await nav.getByText('Проекты', { exact: true }).waitFor()

  // Секция «Чаты»: простой чат и чат с папкой без проекта (с меткой папки).
  await nav.getByText('Чаты', { exact: true }).waitFor()
  await nav.getByText('Просто чат', { exact: true }).waitFor()
  await nav.getByText('Заметки в папке', { exact: true }).waitFor()
  await nav.getByText('Notes', { exact: true }).waitFor()
  // Секция «Проекты»: проект с двумя папками; чат во второй папке помечен её именем.
  await nav.getByText('Alpha', { exact: true }).waitFor()
  await nav.getByText('Работа в доп. папке', { exact: true }).waitFor()
  await nav.getByText('AlphaDocs', { exact: true }).waitFor()
  await nav.getByText('Чат Beta', { exact: true }).waitFor()
  // Простой чат и чат без папки не имеют метки папки.
  assert.equal(await nav.locator('button', { hasText: 'Просто чат' }).getByText('Без папки').count(), 0)
  // Порядок секций: все проекты выше чатов без проекта.
  const navText = await nav.innerText()
  assert(navText.indexOf('Чат Beta') < navText.indexOf('Чаты'))
  assert(navText.indexOf('Чат Beta') < navText.indexOf('Просто чат'))

  // Привязка чата к проекту из меню «…»: папка становится основной папкой проекта.
  await nav.getByRole('button', { name: 'Действия с чатом «Заметки в папке»', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Добавить в проект…' }).click()
  const bindProject = page.waitForResponse((r) => r.url().endsWith('/api/sessions/c2/folder') && r.request().method() === 'PATCH')
  await page.getByRole('menuitem', { name: /^Alpha/ }).click()
  assert.equal((await bindProject).status(), 200)
  assert.deepEqual(calls.at(-1), { call: 'bindSession', id: 'c2', cwd: A1, projectId: 'alpha' })
  // Чат переехал в проект Alpha и показывается в его группе (между Alpha и Beta).
  await page.waitForFunction(() => {
    const nav = document.querySelector('nav[aria-label="Чаты и проекты"]')
    const text = nav ? nav.innerText : ''
    return text.indexOf('Заметки в папке') > text.indexOf('Alpha') && text.indexOf('Заметки в папке') < text.indexOf('Beta')
  })

  // Чат уже в проекте — пункт меню называется «Переместить в проект…».
  await nav.getByRole('button', { name: 'Действия с чатом «Заметки в папке»', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Переместить в проект…' }).waitFor()
  // Привязка папки (без проекта) из меню «…».
  await page.getByRole('menuitem', { name: 'Привязать папку…' }).click()
  const bindFolder = page.waitForResponse((r) => r.url().endsWith('/api/sessions/c2/folder') && r.request().method() === 'PATCH')
  await page.getByRole('menuitemradio', { name: 'Без папки', exact: true }).click()
  assert.equal((await bindFolder).status(), 200)
  assert.deepEqual(calls.at(-1), { call: 'bindSession', id: 'c2', cwd: null, projectId: null })
  // Чат вернулся в секцию «Чаты».
  await nav.getByText('Чаты', { exact: true }).waitFor()
  await nav.getByRole('button', { name: 'Действия с чатом «Заметки в папке»', exact: true }).waitFor()

  // Нативный чат (unified: false) тоже добавляется в проект из меню «…» и переезжает в него.
  await nav.getByRole('button', { name: 'Действия с чатом «Старый чат»', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Добавить в проект…' }).click()
  const bindNative = page.waitForResponse((r) => r.url().endsWith('/api/sessions/c5/folder') && r.request().method() === 'PATCH')
  await page.getByRole('menuitem', { name: /^Beta/ }).click()
  assert.equal((await bindNative).status(), 200)
  assert.deepEqual(calls.at(-1), { call: 'bindSession', id: 'c5', cwd: B1, projectId: 'beta' })
  await page.waitForFunction(() => {
    const text = document.querySelector('nav[aria-label="Чаты и проекты"]')?.innerText || ''
    return text.indexOf('Старый чат') > text.indexOf('Beta')
  })

  // Новая сессия в проекте: POST /api/sessions с основной папкой и projectId.
  const createSession = page.waitForResponse((r) => r.url().endsWith('/api/sessions') && r.request().method() === 'POST')
  await nav.getByRole('button', { name: 'Новая сессия в проекте «Alpha»', exact: true }).click()
  assert.equal((await createSession).status(), 200)
  assert.deepEqual(calls.at(-1), { call: 'createSession', cwd: A1, engine: 'claude', projectId: 'alpha' })
  // У пустого чата виден выбор папки/проекта с именем проекта.
  const folderBtn = page.getByRole('button', { name: 'Папка или проект сессии' })
  await folderBtn.waitFor()
  await folderBtn.getByText('Alpha', { exact: true }).waitFor()
  // Можно выбрать «Без папки» — чат станет простым.
  await folderBtn.click()
  const unbind = page.waitForResponse((r) => r.url().includes('/api/sessions/') && r.url().endsWith('/folder') && r.request().method() === 'PATCH')
  await page.getByRole('menuitemradio', { name: 'Без папки', exact: true }).click()
  assert.equal((await unbind).status(), 200)
  assert.deepEqual(calls.at(-1), { call: 'bindSession', id: sessions[0].id, cwd: null, projectId: null })
  await folderBtn.getByText('Выбрать папку', { exact: true }).waitFor()

  // Новый проект из кнопки «+» над списком проектов; папка выбирается в проводнике.
  await nav.getByRole('button', { name: 'Новый проект', exact: true }).click()
  const dialog = page.getByRole('dialog', { name: 'Новый проект' })
  await dialog.getByLabel('Название').fill('Gamma Project')
  assert.equal(await dialog.locator('.explorer').count(), 0)
  await dialog.getByRole('button', { name: 'Добавить папку…', exact: true }).click()
  const explorer = dialog.locator('.explorer')
  await explorer.getByRole('button', { name: new RegExp(GAMMA) }).first().click()
  await explorer.getByRole('button', { name: 'Добавить папку' }).click()
  await dialog.locator('div.flex.items-center.gap-2.rounded-xl.border').filter({ hasText: GAMMA }).waitFor()
  const createProject = page.waitForResponse((r) => r.url().endsWith('/api/projects') && r.request().method() === 'POST')
  await dialog.getByRole('button', { name: 'Создать проект' }).click()
  assert.equal((await createProject).status(), 200)
  assert.deepEqual(calls.at(-1), { call: 'createProject', name: 'Gamma Project', folders: [GAMMA] })
  await nav.getByText('Gamma Project', { exact: true }).waitFor()

  // Изменение проекта: название, новая папка и назначение её основной.
  await nav.getByRole('button', { name: 'Действия с проектом Alpha', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Настроить проект…' }).click()
  const edit = page.getByRole('dialog', { name: 'Проект «Alpha»' })
  await edit.getByLabel('Название').fill('Alpha Pro')
  // Выбор папки не открыт сразу — только по кнопке «Добавить папку…».
  assert.equal(await edit.locator('.explorer').count(), 0)
  await edit.getByRole('button', { name: 'Добавить папку…', exact: true }).click()
  // Выбор папки открыт на основной папке проекта: выбираем вложенную папку Delta.
  const editExplorer = edit.locator('.explorer')
  await editExplorer.locator('[aria-label="Вложенные папки"]').getByRole('button', { name: 'Delta', exact: true }).click()
  await editExplorer.getByRole('button', { name: 'Добавить папку' }).click()
  const deltaRow = edit.locator('div.flex.items-center.gap-2.rounded-xl.border').filter({ hasText: DELTA })
  await deltaRow.getByRole('button', { name: 'Основная' }).click()
  const save = page.waitForResponse((r) => r.url().includes('/api/projects/') && r.request().method() !== 'GET' && r.url().endsWith('/primary'))
  await edit.getByRole('button', { name: 'Сохранить' }).click()
  assert.equal((await save).status(), 200)
    assert.deepEqual(calls.filter((call) => ['renameProject', 'addFolder', 'setPrimary'].includes(call.call)).map((call) => call.call),
    ['renameProject', 'addFolder', 'setPrimary'])
  assert.deepEqual(calls.at(-1), { call: 'setPrimary', path: DELTA })
  await nav.getByText('Alpha Pro', { exact: true }).waitFor()

  // Новый простой чат: в центре явно сказано «Обычный чат» и есть плитки привязки.
  await page.getByRole('button', { name: 'Новая сессия', exact: true }).click()
  await page.getByRole('heading', { name: /Обычный чат/ }).waitFor()
  await page.getByRole('button', { name: 'Сессия в существующем проекте', exact: true }).waitFor()
  // Плитка «Сессия в существующем проекте» открывает выбор проектов и привязывает пустой чат.
  await page.getByRole('button', { name: 'Сессия в существующем проекте', exact: true }).click()
  await page.getByRole('menuitem', { name: /^Beta/ }).waitFor()
  const bindPlain = page.waitForResponse((r) => r.url().includes('/api/sessions/') && r.url().endsWith('/folder') && r.request().method() === 'PATCH')
  await page.getByRole('menuitem', { name: /^Beta/ }).click()
  assert.equal((await bindPlain).status(), 200)
  assert.deepEqual(calls.at(-1), { call: 'bindSession', id: sessions[0].id, cwd: B1, projectId: 'beta' })
  await page.getByRole('heading', { name: /Чат в проекте «Beta»/ }).waitFor()
  assert.equal(await page.getByRole('button', { name: 'Сессия в существующем проекте', exact: true }).count(), 0)

  // «Сессия в новом проекте»: создаём проект и сразу получаем чат в нём.
  await page.getByRole('button', { name: 'Новая сессия', exact: true }).click()
  await page.getByRole('heading', { name: /Обычный чат/ }).waitFor()
  await page.getByRole('button', { name: 'Сессия в новом проекте', exact: true }).click()
  const newDialog = page.getByRole('dialog', { name: 'Новый проект' })
  await newDialog.getByLabel('Название').fill('Omega')
  await newDialog.getByRole('button', { name: 'Добавить папку…', exact: true }).click()
  const omegaExplorer = newDialog.locator('.explorer')
  await omegaExplorer.getByRole('button', { name: /Omega/ }).first().click()
  await omegaExplorer.getByRole('button', { name: 'Добавить папку' }).click()
  const createOmega = page.waitForResponse((r) => r.url().endsWith('/api/projects') && r.request().method() === 'POST')
  const bindNew = page.waitForResponse((r) => r.url().includes('/api/sessions/') && r.url().endsWith('/folder') && r.request().method() === 'PATCH')
  await newDialog.getByRole('button', { name: 'Создать проект' }).click()
  const omega = await (await createOmega).json()
  assert.equal((await bindNew).status(), 200)
  assert.deepEqual(calls.at(-1), { call: 'bindSession', id: sessions[0].id, cwd: OMEGA, projectId: omega.id })
  await nav.getByText('Omega', { exact: true }).waitFor()
  await page.getByRole('heading', { name: /Чат в проекте «Omega»/ }).waitFor()

  // В «Избранном» проекта больше нет — и в списке чатов тоже.
  // Фаза 2: у чата с сообщениями папку тоже можно сменить — с предупреждением о новой нативной сессии Claude.
  await nav.getByRole('button').filter({ hasText: 'Работа в доп. папке' }).click()
  await page.getByText('Ответ ассистента', { exact: true }).waitFor()
  const liveFolderBtn = page.getByRole('button', { name: 'Папка или проект сессии' })
  await liveFolderBtn.waitFor()
  assert.equal(await liveFolderBtn.isDisabled(), false)
  const dialogs = []
  let acceptNext = false
  page.on('dialog', async (dialog) => {
    dialogs.push(dialog.message())
    if (acceptNext) await dialog.accept()
    else await dialog.dismiss()
  })
  const bindsBefore = calls.filter((call) => call.call === 'bindSession').length
  await liveFolderBtn.click()
  await page.getByRole('menuitemradio', { name: 'Без папки', exact: true }).click()
  await page.waitForTimeout(100)
  assert.equal(dialogs.length, 1, 'Отмена в предупреждении не меняет папку')
  assert.match(dialogs[0], /Claude начнёт новую нативную сессию/)
  assert.equal(calls.filter((call) => call.call === 'bindSession').length, bindsBefore, 'PATCH не отправлен после отмены')
  acceptNext = true
  await liveFolderBtn.click()
  const liveBind = page.waitForResponse((r) => r.url().endsWith('/api/sessions/c1/folder') && r.request().method() === 'PATCH')
  await page.getByRole('menuitemradio', { name: /^Beta/ }).first().click()
  assert.equal((await liveBind).status(), 200)
  assert.deepEqual(calls.at(-1), { call: 'bindSession', id: 'c1', cwd: B1, projectId: 'beta' })
  await liveFolderBtn.getByText('Beta', { exact: true }).waitFor()
  // Чат переехал в проект Beta.
  await page.waitForFunction(() => {
    const nav = document.querySelector('nav[aria-label="Чаты и проекты"]')
    const text = nav ? nav.innerText : ''
    return text.indexOf('Работа в доп. папке') > text.indexOf('Beta')
  })
  // Пока агент отвечает, кнопка смены папки недоступна.
  const stateEvent = (seq, running) => JSON.stringify({
    type: 'event', sid: 'c1', seq, ev: { op: 'state', running, queued: 0, model: null, started: null },
  })
  socket.send(stateEvent(1, true))
  await page.waitForFunction(() => {
    const button = document.querySelector('button[aria-label="Папка или проект сессии"]')
    return !!button && button.disabled
  })
  socket.send(stateEvent(2, false))
  await page.waitForFunction(() => {
    const button = document.querySelector('button[aria-label="Папка или проект сессии"]')
    return !!button && !button.disabled
  })

  // API-провайдеры видны в списке «Аккаунт по умолчанию»; выбор делает их агентом новых чатов.
  await page.locator('button[title^="Claude ·"]').click()
  const pickDefault = page.waitForResponse((r) => r.url().endsWith('/api/accounts/default') && r.request().method() === 'POST')
  await page.getByRole('menuitem', { name: /^OpenRouter/ }).click()
  assert.equal((await pickDefault).status(), 200)
  assert.deepEqual(calls.at(-1), { call: 'defaultAccount', engine: 'api', id: 'a1' })
  await page.waitForFunction(() => localStorage.getItem('engine') === 'api')
  await page.locator('button[title^="API · OpenRouter"]').waitFor()
  const createApi = page.waitForResponse((r) => r.url().endsWith('/api/sessions') && r.request().method() === 'POST')
  await page.locator('aside').getByRole('button', { name: 'Новая сессия', exact: true }).click()
  assert.equal((await createApi).request().postDataJSON().engine, 'api')
  await page.getByRole('button', { name: 'Агент для следующего сообщения' }).getByText('OpenRouter', { exact: true }).waitFor()

  assert.deepEqual(errors, [])
  console.log('projects: ok')
} finally {
  await browser.close()
}
