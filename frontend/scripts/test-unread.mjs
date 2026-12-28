// Own the shared browser first, and open a tab at TEST_ORIGIN/?unread-test=1.
// Usage: node scripts/test-unread.mjs <loopback-CDP-port>
// All API and WebSocket traffic in that tab is mocked; no live agents are used.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const port = process.argv[2]
assert.match(port || '', /^\d+$/)
const origin = process.env.TEST_ORIGIN || 'http://127.0.0.1:5173'
const browser = await chromium.connectOverCDP(`http://127.0.0.1:${port}`)
const page = browser.contexts().flatMap(c => c.pages()).find(p => p.url().startsWith(`${origin}/?unread-test=1`))
assert.ok(page, 'Open the unread-test tab in the already-owned shared browser first')
page.setDefaultTimeout(5000)
const errors = []
page.on('pageerror', error => errors.push(error.message))
const cwd = 'D:/Projects/Example'
const sessions = ['claude', 'codex'].map((engine, i) => ({
  id: `unread-${engine}`, engine, title: i ? 'Второй чат' : 'Первый чат', cwd,
  updated: Date.now() - i * 1000, created: null, branch: null, accounts: { claude: 'c1', codex: null }, running: false,
}))
const running = new Set()
let socket
let holdSnapshot = false
const snapshot = sid => ({
  type: 'snapshot', sid, cwd, engine: sessions.find(s => s.id === sid).engine,
  items: [{ kind: 'text', id: 'answer', text: 'Ответ ассистента' }], seq: 0,
  prefs: { model: null, mode: 'default', effort: null },
  state: { running: running.has(sid), queued: 0, model: null, started: null },
})
await page.route('**/api/**', async route => {
  const path = new URL(route.request().url()).pathname
  const data = {
    '/api/auth/me': { authenticated: true, totp: false },
    '/api/meta': { models: [], efforts: [], modes: [], roots: [], default_model: null, default_mode: 'default' },
    '/api/projects': [],
    '/api/projects/known-folders': [],
    '/api/addons': [],
    '/api/argus': { supported: false },
    '/api/scenarios': { scenarios: [], templates: [], runs: [] },
    '/api/activity': { agents: [], feed: [] },
    '/api/accounts': { accounts: [{ id: 'c1', engine: 'claude', name: 'Аккаунт', email: null, kind: 'system', status: 'ok', isDefault: true }], defaultAccount: { claude: 'c1', codex: null } },
    '/api/limits/claude': { limits: null },
    '/api/limits/claude/resets': { available: 0, cooldownUntil: null, updated: Date.now() / 1000, grants: [] },
    '/api/ui-prefs': {},
    '/api/delegation/team': { workers: [] },
    '/api/projects/hidden': [],
    '/api/sessions': sessions,
    '/api/jobs': { engine: 'codex', tasks: [], status: { state: 'idle', error: null, at: null }, found: true },
    '/api/limits/codex': { limits: null },
  }[path]
  assert.notEqual(data, undefined, `Unexpected API request: ${path}`)
  await route.fulfill({ json: data })
})
await page.routeWebSocket('**/api/ws', ws => {
  socket = ws
  ws.onMessage(raw => {
    const message = JSON.parse(String(raw))
    if (message.op === 'subscribe' && !holdSnapshot) ws.send(JSON.stringify(snapshot(message.sid)))
  })
  ws.send(JSON.stringify({ type: 'hello', running: [...running] }))
})
await page.evaluate(() => localStorage.removeItem('chatActivity:v1'))
await page.addInitScript(() => {
  window.testFocused = true
  window.testVisible = true
  document.hasFocus = () => window.testFocused
  Object.defineProperty(document, 'visibilityState', { get: () => window.testVisible ? 'visible' : 'hidden' })
})
const status = async (sid, busy) => {
  if (busy) running.add(sid)
  else running.delete(sid)
  sessions.find(s => s.id === sid).running = busy
  socket.send(JSON.stringify({ type: 'status', sid, running: busy }))
  await page.waitForFunction(async ({ sid, busy }) => {
    const { useStore } = await import('/src/store.ts')
    return useStore.getState().running.has(sid) === busy
  }, { sid, busy })
}
const unread = (root = page) => root.getByRole('img', { name: 'Непрочитанный ответ', exact: true })
const row = title => page.locator('aside nav button').filter({ hasText: title })
const open = async title => {
  if ((await page.viewportSize()).width < 768) await page.locator('main header button').filter({ has: page.locator('.lucide-menu') }).click()
  await row(title).click()
  await page.getByText('Ответ ассистента', { exact: true }).waitFor()
}
const waitUnread = async sid => page.waitForFunction(async sid => {
  const { useStore } = await import('/src/store.ts')
  return useStore.getState().unread.has(sid)
}, sid)

try {
  await page.setViewportSize({ width: 1280, height: 900 })
  await page.goto(`${origin}/?unread-test=1`)
  await open('Первый чат')
  assert.equal(await unread(row('Второй чат')).count(), 0, 'Old chats start without unread markers')
  await status('unread-codex', true)
  await row('Второй чат').getByTitle('Работает', { exact: true }).waitFor()
  await status('unread-codex', false)
  await unread(row('Второй чат')).waitFor()
  assert.equal(await row('Второй чат').getByTitle('Работает', { exact: true }).count(), 0)
  await page.reload()
  await unread(row('Второй чат')).waitFor()

  // A collapsed project must still advertise its unread chat.
  const group = page.locator('aside nav button').filter({ has: page.getByTitle(cwd, { exact: true }) })
  await group.click()
  await page.getByRole('img', { name: 'Есть непрочитанные ответы', exact: true }).waitFor()
  await group.click()
  holdSnapshot = true
  await row('Второй чат').click()
  assert.equal(await unread(row('Второй чат')).count(), 1, 'Selecting alone does not clear an unloaded answer')
  holdSnapshot = false
  socket.send(JSON.stringify(snapshot('unread-codex')))
  await unread(row('Второй чат')).waitFor({ state: 'detached' })
  await status('unread-codex', true)
  await status('unread-codex', false)
  assert.equal(await unread(row('Второй чат')).count(), 0, 'A visible answer is already read')

  // Even the selected chat is unread when its answer arrives in the background.
  await page.evaluate(() => { window.testFocused = false; window.testVisible = false })
  await status('unread-codex', true)
  await status('unread-codex', false)
  await unread(row('Второй чат')).waitFor()
  await page.evaluate(() => {
    window.testFocused = true
    window.testVisible = true
    document.dispatchEvent(new Event('visibilitychange'))
    window.dispatchEvent(new Event('focus'))
  })
  await unread(row('Второй чат')).waitFor({ state: 'detached' })

  // A reply finishing while the page is closed is detected by the next hello.
  await status('unread-claude', true)
  running.delete('unread-claude')
  sessions[0].running = false
  await page.reload()
  await unread(row('Первый чат')).waitFor()
  await open('Первый чат')
  await unread(row('Первый чат')).waitFor({ state: 'detached' })

  await page.setViewportSize({ width: 430, height: 844 })
  await status('unread-codex', true)
  await status('unread-codex', false)
  await page.locator('main header button').filter({ has: page.locator('.lucide-menu') }).click()
  await unread(row('Второй чат')).waitFor()
  await page.screenshot({ path: '../screenshots/unread-mobile.png', animations: 'disabled' })
  await row('Второй чат').click()
  await unread(row('Второй чат')).waitFor({ state: 'detached' })
  await page.getByText('Ответ ассистента', { exact: true }).waitFor()
  await status('unread-claude', true)
  await status('unread-claude', false)
  await waitUnread('unread-claude')
  await page.setViewportSize({ width: 1280, height: 900 })
  await page.screenshot({ path: '../screenshots/unread-desktop.png', animations: 'disabled' })
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false)
  assert.deepEqual(errors, [])
  console.log('Unread: completion, persistence, loaded snapshots, visible/background chats, offline completion, collapsed projects and mobile sidebar passed')
  process.exit(0)
} catch (error) {
  console.error(error)
  process.exit(1)
}
