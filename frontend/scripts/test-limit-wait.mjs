// Offline browser regression: Vite dev server, mocked API and WebSocket, no subscription use.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const base = process.env.TEST_ORIGIN || 'http://127.0.0.1:5173'
const shots = process.env.SHOTS
const browser = await chromium.launch({ channel: 'msedge' })
const cwd = 'D:/Projects/Example'
const sid = 'limit-chat'
const account = (id, engine, name) => ({ id, engine, name, email: null, kind: 'managed', status: 'ok', isDefault: id.endsWith('1') })
const session = (id, title) => ({ id, engine: 'claude', title, cwd, updated: Date.now(), created: null, branch: null,
  accounts: { claude: 'c1', codex: 'x1' }, running: false, unified: true })

try {
  for (const mobile of [false, true]) {
    const context = await browser.newContext({ viewport: mobile ? { width: 390, height: 844 } : { width: 1440, height: 900 }, isMobile: mobile, hasTouch: mobile })
    const page = await context.newPage()
    page.setDefaultTimeout(5000)
    const errors = []
    const calls = []
    let socket
    let engine = 'claude'
    let accounts = { claude: 'c1', codex: 'x1', api: null }
    page.on('pageerror', (error) => errors.push(error.message))
    const until = Math.floor(Date.now() / 1000) + 2 * 86400
    const wait = { until, engine: 'claude', account: 'c1', window: 'five_hour' }
    await page.route('**/api/**', async (route) => {
      const url = new URL(route.request().url())
      if (url.pathname.includes('/limit-wait')) {
        calls.push(`${route.request().method()} ${url.pathname}`)
        return route.fulfill({ json: { ok: true } })
      }
      const data = {
        '/api/auth/me': { authenticated: true, totp: false },
        '/api/meta': { models: [], efforts: [], modes: [], roots: [], default_model: null, default_mode: 'default' },
        '/api/projects': [], '/api/projects/hidden': [], '/api/addons': [],
        '/api/accounts': { accounts: [account('c1', 'claude', 'Основной'), account('c2', 'claude', 'Рабочий'), account('x1', 'codex', 'Codex')], defaultAccount: { claude: 'c1', codex: 'x1' } },
        '/api/sessions': [session(sid, 'Отчёт за декабрь'), session('other', 'Соседний чат')],
        '/api/limits/codex': { limits: null }, '/api/limits/claude/resets': { resets: null },
      }[url.pathname]
      return route.fulfill({ json: data ?? {} })
    })
    const send = (message) => socket.send(JSON.stringify(message))
    const snapshot = (running = false) => ({ type: 'snapshot', sid, cwd, engine, unified: true, accounts, seq: 0,
      items: [{ kind: 'user', id: 'u', text: 'Собери отчёт', images: 0 },
        { kind: 'text', id: 't', text: "You've hit your 5-hour limit · resets 6:20pm (Asia/Tomsk)", engine: 'claude' },
        { kind: 'error', id: 'e', text: 'Ошибка API: rate_limit' }],
      prefs: { model: null, mode: 'default', effort: null }, state: { running, queued: 0, model: null, started: null } })
    await page.routeWebSocket('**/api/ws', (ws) => {
      socket = ws
      ws.onMessage((raw) => { if (JSON.parse(String(raw)).op === 'subscribe') send(snapshot()) })
      send({ type: 'hello', running: [], limitWaits: { [sid]: wait } })
    })
    await page.goto(`${base}/#/s/${sid}`)
    await page.evaluate(async (id) => (await import('/src/store.ts')).select(id), sid)
    const bar = page.locator('[data-limit-wait]')
    await bar.waitFor()
    assert.match(await bar.innerText(), /Лимит Claude · Основной исчерпан\. Агент продолжит сам/)
    assert.equal(await bar.getByRole('button', { name: /Продолжить сейчас/ }).count(), 0, 'на исчерпанном профиле продолжать нечем')
    if (!mobile) assert.equal(await page.getByLabel('Ждёт сброса лимита').count(), 1)

    // Другой аккаунт Claude, затем другой агент: можно продолжить сразу.
    accounts = { ...accounts, claude: 'c2' }
    send({ type: 'session_accounts', sid, accounts })
    await bar.getByRole('button', { name: 'Продолжить сейчас с Claude · Рабочий' }).waitFor()
    engine = 'codex'
    send(snapshot())
    await bar.getByRole('button', { name: 'Продолжить сейчас с Codex' }).waitFor()
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true, 'нет горизонтальной прокрутки')
    if (shots) await page.screenshot({ path: `${shots}/limit-wait-${mobile ? 'mobile' : 'desktop'}.png` })
    await bar.getByRole('button', { name: 'Продолжить сейчас с Codex' }).click()
    await bar.getByRole('button', { name: 'Не продолжать' }).click()
    assert.deepEqual(calls, [`POST /api/sessions/${sid}/limit-wait/resume`, `DELETE /api/sessions/${sid}/limit-wait`])

    // Во время ответа плашка скрыта, а после отмены на сервере исчезает совсем.
    send(snapshot(true))
    await bar.waitFor({ state: 'detached' })
    send(snapshot())
    await bar.waitFor()
    send({ type: 'limit_wait', sid, wait: null })
    await bar.waitFor({ state: 'detached' })
    send({ type: 'limit_wait', sid, wait })
    await bar.waitFor()
    assert.deepEqual(errors, [])
    await context.close()
  }
  console.log('OK: limit wait bar')
} finally {
  await browser.close()
}
