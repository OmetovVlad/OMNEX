// Аддоны v2: панель в песочнице, мост postMessage, настройки, вставка в чат и новый чат.
// Запуск: npm run dev (порт 5173), затем node scripts/test-addons.mjs
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const browser = await chromium.launch({ channel: process.env.TEST_CHANNEL || 'msedge' })
const page = await browser.newPage({ viewport: { width: 1400, height: 900 }, colorScheme: 'dark' })
page.setDefaultTimeout(8000)
const errors = []
page.on('pageerror', (error) => errors.push(error.message))

const CSP = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:; media-src data: blob:; connect-src 'none'; form-action 'none'; base-uri 'none'"
const PANEL = `<!doctype html><meta http-equiv="Content-Security-Policy" content="${CSP}"><html><body style="background:var(--bg)">
<h1 id="state">…</h1><pre id="log"></pre>
<button id="fetch">fetch</button><button id="insert">insert</button><button id="start">start</button>
<button id="direct">direct</button><button id="storage">storage</button><button id="settings">settings</button>
<script>
let n = 0; const pending = {}
const call = (method, params) => new Promise((resolve, reject) => {
  const id = 'r' + (++n); pending[id] = { resolve, reject }
  parent.postMessage({ type: 'omnex:request', id, method, params }, '*')
})
const log = (x) => { document.getElementById('log').textContent += JSON.stringify(x) + '\\n' }
addEventListener('message', (e) => {
  const m = e.data
  if (m.type === 'omnex:response') { const p = pending[m.id]; delete pending[m.id]; m.ok ? p.resolve(m.result) : p.reject(m.error) }
  if (m.type === 'omnex:event') log({ event: m.event, chat: m.data && m.data.chat ? m.data.chat.id : undefined, configured: m.data && m.data.configured })
})
call('init').then((r) => { document.getElementById('state').textContent = r.addon.name + ':' + r.theme.mode + ':' + r.settings.configured + ':' + (r.context.chat ? r.context.chat.id : 'none') })
document.getElementById('fetch').onclick = () => call('fetch', { url: 'https://api.example.test/graphql', method: 'POST', body: '{}' }).then(log, log)
document.getElementById('insert').onclick = () => call('composer.insert', { text: 'Задача ENG-1' }).then(log, log)
document.getElementById('start').onclick = () => call('chat.start', { prompt: 'Возьми ENG-2', cwd: null, send: false }).then(log, log)
document.getElementById('direct').onclick = () => fetch('/api/addons').then(() => log('direct-ok'), () => log('direct-blocked'))
document.getElementById('storage').onclick = () => call('storage.set', { data: { view: 'mine' } }).then(() => call('storage.get')).then(log, log)
document.getElementById('settings').onclick = () => call('settings.open').then(log, log)
try { localStorage.x = 1; log('ls-ok') } catch { log('ls-blocked') }
</script></body></html>`

const session = { id: 'sample', title: 'Проверка', engine: 'claude', cwd: 'D:\\\\Work\\\\app', folder: 'D:\\\\Work\\\\app', updated: Date.now() }
let addon = {
  repo: 'Sample/Linear', commit: 'c'.repeat(40), revision: 'a'.repeat(40), installed: 1, icon: null,
  manifest: { schema_version: 2, type: 'addon', name: 'Linear', description: 'Задачи', version: '1.0.0',
    actions: [{ label: 'Отчёт в Linear', text: 'Отчитайся в задаче' }],
    settings: [{ key: 'api_key', label: 'API key', secret: true, required: true, placeholder: 'lin_api_…', help: '', link: 'https://linear.app/settings/account/security' }],
    network: [{ origin: 'https://api.example.test', headers: { Authorization: '{{api_key}}' } }],
    mcp: [{ name: 'linear', url: 'https://mcp.linear.app/mcp', headers: { Authorization: 'Bearer {{api_key}}' } }],
    panel: { title: 'Linear', entry: 'dist/index.html', icon: '', images: [] } },
  settings: { configured: false, values: {}, secrets: { api_key: false }, mcp: true },
}
const calls = []
let storage = {}
let created = 0

await page.route('https://telegram.org/**', (route) => route.abort())
await page.route('**/api/**', async (route) => {
  const request = route.request()
  const url = new URL(request.url())
  const body = request.postDataJSON?.() ?? null
  if (url.pathname.startsWith('/api/addons')) calls.push(`${request.method()} ${url.pathname}`)
  if (url.pathname === '/api/addons') return route.fulfill({ json: [addon] })
  if (url.pathname === '/api/addons/Sample/Linear/panel') return route.fulfill({ json: { html: PANEL } })
  if (url.pathname === '/api/addons/Sample/Linear/fetch') return route.fulfill({ json: { status: 200, headers: {}, body: JSON.stringify({ got: body }) } })
  if (url.pathname === '/api/addons/Sample/Linear/storage') {
    if (request.method() === 'PUT') storage = body.data
    return route.fulfill({ json: request.method() === 'PUT' ? {} : storage })
  }
  if (url.pathname === '/api/addons/Sample/Linear/settings') {
    assert.equal(body.values.api_key, 'lin_api_test')
    addon = { ...addon, settings: { configured: true, values: {}, secrets: { api_key: true }, mcp: body.mcp } }
    return route.fulfill({ json: addon })
  }
  if (url.pathname === '/api/sessions' && request.method() === 'POST') {
    created++
    return route.fulfill({ json: { id: 'new-chat', cwd: body.cwd || 'D:\\Work', accounts: {} } })
  }
  const data = {
    '/api/auth/me': { authenticated: true, totp: false },
    '/api/meta': { models: [], efforts: [], modes: [], roots: [], default_model: null, default_mode: 'default' },
    '/api/projects': [], '/api/projects/known-folders': [], '/api/projects/hidden': [],
    '/api/accounts': { accounts: [], defaultAccount: { claude: null, codex: null } },
    '/api/sessions': [session], '/api/jobs': { tasks: [], status: { state: 'idle' }, found: true },
  }[url.pathname]
  return route.fulfill({ json: data ?? {} })
})
await page.routeWebSocket('**/api/ws', (socket) => {
  socket.onMessage((raw) => {
    const message = JSON.parse(String(raw))
    if (message.op !== 'subscribe') return
    socket.send(JSON.stringify({ type: 'snapshot', sid: message.sid, cwd: session.cwd, folder: session.folder, engine: 'claude', seq: 0,
      items: [], prefs: { model: null, mode: 'default', effort: null }, state: { running: false, queued: 0, model: null, started: null } }))
  })
  socket.send(JSON.stringify({ type: 'hello', running: [] }))
})

await page.goto('http://localhost:5173/')
await page.getByText('Проверка').first().click()

// Кнопка аддона в колонке инструментов, с точкой «не настроен».
const rail = page.getByRole('navigation', { name: 'Инструменты' })
const tool = rail.getByRole('button', { name: 'Linear' })
await tool.click()
const frame = page.frameLocator('iframe[title="Linear"]')
await frame.locator('#state').filter({ hasText: 'Linear:dark:false:sample' }).waitFor()
const log = frame.locator('#log')
await log.filter({ hasText: 'ls-blocked' }).waitFor()

// Прямой запрос из песочницы запрещён CSP; через мост — проходит.
await frame.locator('#direct').click()
await log.filter({ hasText: 'direct-blocked' }).waitFor()
await frame.locator('#fetch').click()
await log.filter({ hasText: 'api.example.test' }).waitFor()
await frame.locator('#storage').click()
await log.filter({ hasText: '"view":"mine"' }).waitFor()

// Настройки открываются из панели; секрет вводится в Omnex, панель получает событие settings.
await frame.locator('#settings').click()
const dialog = page.getByRole('dialog').filter({ hasText: 'Настройки · Linear' })
await dialog.getByLabel('API key').fill('lin_api_test')
await dialog.getByRole('button', { name: 'Сохранить' }).click()
await log.filter({ hasText: '"configured":true' }).waitFor()

// Вставка в открытый чат дописывает текст в поле ввода.
const composer = page.locator('textarea').first()
await composer.fill('Черновик')
await frame.locator('#insert').click()
await page.waitForFunction(() => document.querySelector('textarea')?.value === 'Черновик\n\nЗадача ENG-1')

// Новый чат с черновиком из панели.
await frame.locator('#start').click()
await log.filter({ hasText: 'new-chat' }).waitFor()
assert.equal(created, 1)
await page.waitForFunction(() => [...document.querySelectorAll('textarea')].some((t) => t.value === 'Возьми ENG-2'))
await log.filter({ hasText: '"chat":"new-chat"' }).waitFor()

// Шаблон аддона доступен в поле ввода.
await page.getByRole('button', { name: 'Шаблоны аддонов' }).click()
await page.getByRole('menuitem', { name: /Отчёт в Linear/ }).waitFor()
await page.keyboard.press('Escape')

await page.screenshot({ path: process.env.SHOT || 'D:/tmp/addon-panel.png' })
assert.deepEqual(errors, [])
assert.ok(calls.includes('PUT /api/addons/Sample/Linear/settings'))
await browser.close()
console.log('addons: ok')
