// Start Vite, then run with TEST_ORIGIN=http://localhost:5173.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const browser = await chromium.launch({ channel: process.env.TEST_CHANNEL || 'msedge' })
const page = await browser.newPage({ viewport: { width: 1280, height: 900 } })
page.setDefaultTimeout(5000)
const errors = []
page.on('pageerror', (error) => errors.push(error.message))
const project = 'D:/Projects/Alpha'
const parent = (id, title) => ({
  id, title, cwd: project, folder: project, projectId: 'alpha', engine: 'claude', updated: Date.now(),
  created: null, branch: null, accounts: { claude: null, codex: null }, running: false,
})
const sessions = [{ ...parent('history', 'История проекта'), has_subagents: true }, parent('live', 'Текущая работа')]
const agent = (id, description, fields = {}) => ({
  id, description, name: 'Исполнитель', kind: 'agent', parent: null, engine: 'codex',
  status: 'completed', started: 1, ended: 2, items: 1, ...fields,
})
const nodes = {
  history: [
    agent('delegate', 'Проверка проекта', { source: 'delegation' }),
    agent('nested', 'Проверка тестов', { parent: 'delegate' }),
    agent('shell', 'Служебная команда', { kind: 'shell' }),
  ],
  live: [],
}
let socket
const branchesLoaded = []
const feedsLoaded = []

await page.route('**/api/**', async (route) => {
  const path = new URL(route.request().url()).pathname
  const branch = path.match(/^\/api\/sessions\/([^/]+)\/agents$/)
  if (branch) {
    branchesLoaded.push(branch[1])
    return route.fulfill({ json: { nodes: nodes[branch[1]] } })
  }
  const feed = path.match(/^\/api\/sessions\/([^/]+)\/agents\/([^/]+)\/items$/)
  if (feed) {
    feedsLoaded.push([feed[1], feed[2]])
    return route.fulfill({ json: { items: [{ id: 'reply', kind: 'text', text: 'Результат проверки' }] } })
  }
  const data = {
    '/api/auth/me': { authenticated: true, totp: false },
    '/api/meta': { models: [], efforts: [], modes: [], roots: [], default_model: null, default_mode: 'default' },
    '/api/projects': [{ id: 'alpha', name: 'Alpha', folders: [{ path: project, primary: true }], hidden: false, hiddenAt: null, createdAt: 1 }],
    '/api/projects/known-folders': [],
    '/api/projects/hidden': [],
    '/api/addons': [],
    '/api/argus': { supported: false },
    '/api/scenarios': { scenarios: [], templates: [], runs: [] },
    '/api/activity': { agents: [], feed: [] },
    '/api/accounts': { accounts: [], defaultAccount: { claude: null, codex: null } },
    '/api/sessions': sessions,
    '/api/jobs': { tasks: [], status: { state: 'idle' }, found: true },
    '/api/limits/codex': { limits: null },
  }[path]
  return route.fulfill({ json: data ?? {} })
})
await page.routeWebSocket('**/api/ws', (ws) => {
  socket = ws
  ws.onMessage((raw) => {
    const { op, sid } = JSON.parse(String(raw))
    if (op !== 'subscribe') return
    ws.send(JSON.stringify({
      type: 'snapshot', sid, cwd: project, folder: project, projectId: 'alpha', engine: 'claude',
      items: [{ id: 'answer', kind: 'text', text: 'Основной ответ' }], seq: 0,
      prefs: { model: null, mode: 'default', effort: null }, state: { running: false, queued: 0, model: null, started: null },
    }))
    ws.send(JSON.stringify({ type: 'agents', sid, nodes: nodes[sid], replace: true }))
  })
  ws.send(JSON.stringify({ type: 'hello', running: [] }))
})

try {
  await page.goto(process.env.TEST_ORIGIN || 'http://localhost:5173')
  const nav = page.getByRole('navigation', { name: 'Чаты и проекты' })
  const toggle = nav.getByRole('button', { name: 'Субагенты чата «История проекта»' })
  const delegated = nav.getByRole('button', { name: 'Проверка проекта', exact: true })
  const nested = nav.getByRole('button', { name: 'Проверка тестов', exact: true })
  await toggle.waitFor()
  assert.equal(await toggle.getAttribute('aria-expanded'), 'false')
  assert.deepEqual(branchesLoaded, [])
  await toggle.click()
  await delegated.waitFor()
  await nested.waitFor()
  assert.deepEqual(branchesLoaded, ['history'])
  assert.equal(await nav.getByText('Служебная команда').count(), 0)
  assert.ok((await nested.boundingBox()).x > (await delegated.boundingBox()).x)

  await toggle.click()
  await nested.waitFor({ state: 'detached' })
  await toggle.click()
  await nested.click()
  await page.getByText('Результат проверки').waitFor()
  assert.deepEqual(feedsLoaded, [['history', 'nested']])
  assert.equal(await nested.getAttribute('aria-current'), 'true')

  nodes.live.push(agent('new', 'Новый субагент', { status: 'running' }))
  socket.send(JSON.stringify({
    type: 'activity', agent: { sid: 'live', engine: 'claude', running: true, updated: Date.now(),
      subagents: [{ id: 'new', kind: 'agent', type: 'Исполнитель', status: 'running' }] },
    events: [],
  }))
  const liveToggle = nav.getByRole('button', { name: 'Субагенты чата «Текущая работа»' })
  await liveToggle.click()
  const child = nav.getByRole('button', { name: /Новый субагент/ })
  await child.waitFor()

  // Ход закончился, а субагент ещё работает: чат отмечен, пока тот не закончит.
  const row = nav.locator('.group').filter({ hasText: 'Текущая работа' })
  const mark = row.getByRole('img', { name: 'Ждёт субагента', exact: true })
  const projectMark = nav.getByRole('img', { name: 'Есть чаты, которые ждут субагентов', exact: true })
  const status = (running) => socket.send(JSON.stringify({ type: 'status', sid: 'live', running }))
  const activity = (kind, state) => socket.send(JSON.stringify({
    type: 'activity', agent: { sid: 'live', engine: 'claude', running: false, updated: Date.now(),
      subagents: [{ id: 'new', kind, type: 'Исполнитель', status: state }] },
    events: [],
  }))
  status(true)
  await row.getByTitle('Работает', { exact: true }).waitFor()
  assert.equal(await mark.count(), 0, 'Во время хода виден только значок работы')
  status(false)
  await mark.waitFor()
  if (process.env.SHOT) await page.screenshot({ path: process.env.SHOT, animations: 'disabled' })
  assert.equal(await row.getByTitle('Работает', { exact: true }).count(), 0)
  assert.equal(await projectMark.count(), 1)
  assert.equal(await nav.locator('.group').filter({ hasText: 'История проекта' }).getByRole('img', { name: 'Ждёт субагента' }).count(), 0)
  activity('agent', 'completed')
  await mark.waitFor({ state: 'detached' })
  assert.equal(await projectMark.count(), 0)
  activity('shell', 'running')
  await page.waitForTimeout(200)
  assert.equal(await mark.count(), 0, 'Фоновая команда — не субагент')
  activity('agent', 'running')
  await mark.waitFor()

  const panel = page.getByRole('complementary', { name: 'Панель задач сессии' })
  await panel.getByTitle('Закрыть', { exact: true }).click()
  await page.setViewportSize({ width: 390, height: 844 })
  await page.locator('main header button').filter({ has: page.locator('.lucide-menu') }).click()
  await child.click()
  await panel.getByText('Новый субагент').waitFor()
  await panel.getByText('Результат проверки').waitFor()
  assert.equal(await child.getAttribute('aria-current'), 'true')
  assert.deepEqual(feedsLoaded.at(-1), ['live', 'new'])
  // На телефоне отметка «Ждёт субагента» видна в строке чата в меню.
  await panel.getByTitle('Закрыть', { exact: true }).click()
  await page.locator('main header button').filter({ has: page.locator('.lucide-menu') }).click()
  await row.getByRole('img', { name: 'Ждёт субагента', exact: true }).waitFor()
  assert.deepEqual(errors, [])
  console.log('subagent sidebar: ok')
} finally {
  await browser.close()
}
