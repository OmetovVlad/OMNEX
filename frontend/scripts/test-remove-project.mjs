// «Удалить из списка» для проекта в левой панели: скрытие, отмена, возврат, новые чаты, защита работающих.
// Usage: start `npx vite --port 5199 --strictPort`, then `node scripts/test-remove-project.mjs`.
// Runs its own headless Edge; all API and WebSocket traffic is mocked, no live agents are used.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const origin = process.env.TEST_ORIGIN || 'http://127.0.0.1:5199'
const browser = await chromium.launch({ channel: 'msedge', headless: true })
const page = await browser.newPage({ viewport: { width: 1280, height: 900 } })
page.setDefaultTimeout(5000)
const errors = []
page.on('pageerror', error => errors.push(error.message))

const ALPHA = 'D:/Projects/Alpha'
const BETA = 'D:/Projects/Beta'
const old = Date.now() - 60_000
const chat = (id, title, cwd, updated = old) => ({
  id, title, cwd, folder: cwd, engine: 'claude', updated, created: null, branch: null,
  accounts: { claude: 'c1', codex: null }, running: false,
})
const sessions = [
  chat('a1', 'Альфа первый', ALPHA), chat('a2', 'Альфа второй', ALPHA),
  chat('b1', 'Бета чат', BETA), chat('n1', 'Чат без папки', null),
]
let hidden = []
const running = new Set()
const posts = []
let socket
const key = path => path?.toLowerCase() || 'no-folder'

await page.route('https://telegram.org/**', route => route.abort())
await page.route('**/api/**', async route => {
  const request = route.request()
  const path = new URL(request.url()).pathname
  if (path === '/api/projects/hidden' && request.method() === 'POST') {
    const body = request.postDataJSON()
    posts.push(body)
    hidden = hidden.filter(item => key(item.path) !== key(body.path))
    if (body.hidden) hidden.push({ path: body.path, at: body.at ?? Date.now() })
    return route.fulfill({ json: hidden })
  }
  const data = {
    '/api/auth/me': { authenticated: true, totp: false },
    '/api/meta': { models: [], efforts: [], modes: [], roots: [], default_model: null, default_mode: 'default' },
    '/api/addons': [],
    '/api/argus': { enabled: false },
    '/api/activity': { agents: [], feed: [] },
    '/api/scenarios': { scenarios: [], templates: [], runs: [] },
    '/api/projects': [],
    '/api/projects/hidden': hidden,
    '/api/accounts': { accounts: [{ id: 'c1', engine: 'claude', name: 'Аккаунт', email: null, kind: 'system', status: 'ok', isDefault: true }], defaultAccount: { claude: 'c1', codex: null } },
    '/api/sessions': sessions,
    '/api/jobs': { engine: 'codex', tasks: [], status: { state: 'idle', error: null, at: null }, found: true },
    '/api/limits/codex': { limits: null },
  }[path]
  assert.notEqual(data, undefined, `Unexpected API request: ${request.method()} ${path}`)
  await route.fulfill({ json: data })
})
await page.routeWebSocket('**/api/ws', ws => {
  socket = ws
  ws.onMessage(raw => {
    const message = JSON.parse(String(raw))
    if (message.op !== 'subscribe') return
    const session = sessions.find(s => s.id === message.sid) ?? { cwd: message.cwd }
    ws.send(JSON.stringify({
      type: 'snapshot', sid: message.sid, cwd: session?.cwd ?? null, folder: session?.cwd ?? null, engine: 'claude',
      items: message.sid === 'draft-b' ? [] : [{ kind: 'text', id: 'answer', text: 'Ответ ассистента' }], seq: 0,
      prefs: { model: null, mode: 'default', effort: null }, state: { running: false, queued: 0, model: null, started: null },
    }))
  })
  ws.send(JSON.stringify({ type: 'hello', running: [...running], hiddenProjects: hidden }))
})

const group = cwd => page.locator('aside nav').getByTitle(cwd, { exact: true })
const toast = page.getByRole('status')
const removeVia = async label => {
  const header = page.locator('aside nav div.group').filter({ hasText: label })
  await header.hover()
  await page.getByRole('button', { name: `Действия с проектом ${label}`, exact: true }).click()
  await page.getByRole('menuitem', { name: /Удалить из списка/ }).click()
}
const openAccountMenu = () => page.locator('aside button[aria-haspopup="menu"]').last().click()

try {
  await page.addInitScript(cwd => {
    localStorage.setItem('drafts', JSON.stringify({ 'draft-b': cwd }))
    sessionStorage.setItem('draft:draft-b', 'Черновик Беты')
  }, BETA)
  await page.goto(`${origin}/?remove-project-test=1`)
  await group(ALPHA).waitFor()

  // Удаление убирает проект и его чаты; тост предлагает вернуть.
  await removeVia('Alpha')
  await group(ALPHA).waitFor({ state: 'detached' })
  assert.equal(await page.getByText('Альфа первый').count(), 0)
  await group(BETA).waitFor()
  await toast.getByText('«Alpha» убран из списка').waitFor()
  await page.screenshot({ path: '../screenshots/remove-project-toast.png', animations: 'disabled' })
  await toast.getByRole('button', { name: 'Вернуть' }).click()
  await group(ALPHA).waitFor()
  assert.deepEqual(posts.at(-1), { path: ALPHA, hidden: false }, 'Undo of a first removal shows the project again')

  // Возврат из меню аккаунта.
  await removeVia('Alpha')
  await group(ALPHA).waitFor({ state: 'detached' })
  await openAccountMenu()
  await page.getByRole('menuitem', { name: /Удалённые проекты/ }).click()
  const removedRow = page.getByRole('menuitem', { name: /Alpha/ })
  await removedRow.getByText(`2 чата · ${ALPHA}`).waitFor()
  await page.screenshot({ path: '../screenshots/remove-project-restore-menu.png', animations: 'disabled' })
  await removedRow.click()
  await group(ALPHA).waitFor()
  await toast.getByText('«Alpha» снова в списке').waitFor()
  await page.getByText('Удалённых проектов нет').waitFor()
  await page.keyboard.press('Escape')

  // Новый чат в удалённом проекте появляется, старые остаются скрытыми.
  await removeVia('Alpha')
  await group(ALPHA).waitFor({ state: 'detached' })
  const firstRemoval = hidden.find(item => item.path === ALPHA).at
  await page.waitForTimeout(5)
  sessions.unshift(chat('a3', 'Альфа новый', ALPHA, Date.now()))
  assert.ok(sessions[0].updated > firstRemoval)
  socket.send(JSON.stringify({ type: 'sessions_changed' }))
  await group(ALPHA).waitFor()
  await page.getByText('Альфа новый').waitFor()
  assert.equal(await page.getByText('Альфа первый').count(), 0, 'Old chats stay removed')

  // Повторное удаление и отмена возвращают прежний момент удаления, а не все старые чаты.
  await removeVia('Alpha')
  await group(ALPHA).waitFor({ state: 'detached' })
  await toast.getByRole('button', { name: 'Вернуть' }).click()
  await page.getByText('Альфа новый').waitFor()
  assert.deepEqual(posts.at(-1), { path: ALPHA, hidden: true, at: firstRemoval })
  assert.equal(await page.getByText('Альфа первый').count(), 0)

  // Проект с работающим чатом не удаляется.
  running.add('b1')
  socket.send(JSON.stringify({ type: 'status', sid: 'b1', running: true }))
  await page.locator('aside nav').getByTitle('Работает').waitFor()
  const before = posts.length
  await removeVia('Beta')
  await toast.getByText('В проекте работает чат — дождитесь окончания ответа').waitFor()
  assert.equal(posts.length, before)
  await group(BETA).waitFor()
  running.delete('b1')
  socket.send(JSON.stringify({ type: 'status', sid: 'b1', running: false }))

  // Открытый чат удаляемого проекта закрывается.
  await page.locator('aside nav button').filter({ hasText: 'Бета чат' }).click()
  await page.getByText('Ответ ассистента', { exact: true }).waitFor()
  await removeVia('Beta')
  await group(BETA).waitFor({ state: 'detached' })
  await page.getByText('Быстрый старт в проекте').waitFor()
  assert.equal(new URL(page.url()).hash, '#/')

  // Скрытие проекта убирает и черновик. Отмена сохраняет набранный текст.
  await toast.getByRole('button', { name: 'Вернуть' }).click()
  await page.locator('aside nav').getByText('Черновик Беты', { exact: true }).click()
  assert.equal(await page.locator('textarea').inputValue(), 'Черновик Беты')
  await removeVia('Beta')
  await group(BETA).waitFor({ state: 'detached' })
  await page.getByText('Быстрый старт в проекте').waitFor()
  assert.equal(new URL(page.url()).hash, '#/')

  // «Без папки» тоже можно убрать.
  await removeVia('Без папки')
  await page.locator('aside nav').getByText('Без папки', { exact: true }).waitFor({ state: 'detached' })
  assert.equal(await page.getByText('Чат без папки').count(), 0)
  assert.deepEqual(posts.at(-1), { path: null, hidden: true })

  // Телефон: кнопка «…» видна без наведения, меню открывается шторкой.
  await page.setViewportSize({ width: 430, height: 844 })
  await page.locator('main header button').filter({ has: page.locator('.lucide-menu') }).click()
  await page.getByRole('button', { name: 'Действия с проектом Alpha', exact: true }).click()
  await page.getByRole('menuitem', { name: /Удалить из списка/ }).waitFor()
  await page.screenshot({ path: '../screenshots/remove-project-mobile.png', animations: 'disabled' })

  assert.deepEqual(errors, [])
  console.log('remove-project: ok')
} finally {
  await browser.close()
}
