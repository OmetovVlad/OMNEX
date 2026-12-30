// Офлайн-запуск установленного веб-приложения: Service Worker отдаёт оболочку,
// а интерфейс и история чата берутся из IndexedDB, пока сеть недоступна или висит.
// Запуск из папки frontend: node scripts/test-offline-launch.mjs
// Собирает прод-бандл во временную папку (frontend/dist не трогает), поднимает
// локальный статический сервер и мокает /api и WebSocket; реальные данные не нужны.
import assert from 'node:assert/strict'
import http from 'node:http'
import { mkdtemp, readFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { dirname, extname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright-core'
import { build } from 'vite'

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const outDir = await mkdtemp(join(tmpdir(), 'omnex-offline-launch-'))

const MIME = {
  '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8', '.json': 'application/json; charset=utf-8',
  '.webmanifest': 'application/manifest+json; charset=utf-8',
  '.png': 'image/png', '.ico': 'image/x-icon', '.woff2': 'font/woff2', '.svg': 'image/svg+xml',
}

// ---------- сборка и статический сервер ----------
await build({ root, logLevel: 'warn', build: { outDir, emptyOutDir: true } })
const state = { slow: false, holdApis: false, noWs: false, held: 0 }
state.holdPromise = new Promise((r) => { state.release = r })
const served = []
const server = http.createServer(async (req, res) => {
  const url = new URL(req.url, 'http://127.0.0.1')
  served.push(url.pathname)
  if (state.slow) await sleep(8000) // очень медленная сеть: SW должен успеть отдать копию
  let path = decodeURIComponent(url.pathname)
  if (path === '/') path = '/index.html'
  const file = join(outDir, path)
  if (!file.startsWith(outDir)) { res.writeHead(403); res.end(); return }
  try {
    const body = await readFile(file)
    res.writeHead(200, { 'Content-Type': MIME[extname(file)] || 'application/octet-stream', 'Cache-Control': 'no-store' })
    res.end(body)
  } catch {
    res.writeHead(404); res.end('not found')
  }
})
await new Promise((res) => server.listen(0, '127.0.0.1', res))
const port = server.address().port
const origin = `http://127.0.0.1:${port}`

const sessions = [{ id: 'chat-a', title: 'Сохранённый чат', cwd: 'D:/Projects/Test', updated: Date.now(), created: null, branch: null, running: false, engine: 'claude' }]
const history = {
  version: 'hA1', previous: 'hA0',
  items: [{ kind: 'user', id: 'u1', text: 'Вопрос из кэша', images: 0 }, { kind: 'text', id: 't1', text: 'Сохранённый ответ' }],
}
const snapshot = (sid, cache) => ({
  type: 'snapshot', sid, cwd: 'D:/Projects/Test', engine: 'claude', seq: 7,
  prefs: { model: null, mode: 'default', effort: null },
  state: { running: false, queued: 0, model: null, started: null },
  items: history.items,
  ...(cache ? { cache: { baseCount: 0, baseVersion: '', version: history.version, previous: history.previous, tokens: {} } } : {}),
})

const browser = await chromium.launch({ headless: true }).catch(() => chromium.launch({ headless: true, channel: 'chrome' }))
let exitCode = 0
try {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 } })
  const page = await context.newPage()
  page.setDefaultTimeout(20000)
  const errors = []
  page.on('pageerror', (e) => errors.push(String(e.message || e)))

  await context.route('**/api/**', async (route) => {
    const url = new URL(route.request().url())
    if (state.holdApis) {
      state.held++
      await state.holdPromise
      await route.abort().catch(() => {})
      return
    }
    const path = url.pathname
    let data = {}
    if (path === '/api/auth/me') data = { authenticated: true, totp: false, chatCacheScope: 'scope-A' }
    else if (path === '/api/sessions') {
      const since = url.searchParams.get('since')
      data = !since ? { version: 'list-v1', sessions } : { version: 'list-v1', changed: [], removed: [] }
    } else if (path === '/api/meta') data = { models: [], codex_models: [], codex_modes: ['default', 'plan', 'acceptEdits', 'bypassPermissions'], efforts: [], modes: ['default', 'acceptEdits', 'plan', 'bypassPermissions'], default_model: null, default_mode: 'default', roots: [], supports_delegation: false }
    else if (path === '/api/projects' || path === '/api/projects/known-folders' || path === '/api/addons') data = []
    else if (path === '/api/accounts') data = { accounts: [], defaultAccount: { claude: null, codex: null, api: null } }
    else if (path.startsWith('/api/jobs')) data = { tasks: [], status: { state: 'idle', error: null, at: null }, found: true }
    else if (path === '/api/scenarios') data = { scenarios: [], templates: [], runs: [] }
    else if (path === '/api/activity') data = { agents: [], feed: [] }
    else if (path === '/api/argus') data = { supported: false, reason: null, homepage: '', enabled: false, mcp: false, autostart: false, app: null, running: false, install: null }
    await route.fulfill({ json: data })
  })
  await context.routeWebSocket('**/api/ws', (ws) => {
    if (state.noWs) { ws.close(); return }
    ws.onMessage((raw) => {
      let m
      try { m = JSON.parse(String(raw)) } catch { return }
      if (m.op === 'auth') ws.send(JSON.stringify({ type: 'hello', running: [] }))
      else if (m.op === 'subscribe') ws.send(JSON.stringify(snapshot(m.sid, 'cache' in m)))
    })
  })

  // 1. Первый онлайн-запуск: интерфейс, история и оболочка сохраняются на устройстве.
  await page.goto(`${origin}/#/s/chat-a`)
  await page.getByText('Сохранённый ответ', { exact: true }).waitFor()
  await page.getByText('Сохранённый чат', { exact: true }).first().waitFor()

  const readIdb = () => page.evaluate(() => new Promise((resolve) => {
    const open = indexedDB.open('omnex-chat-cache')
    open.onerror = () => resolve(null)
    open.onsuccess = () => {
      const db = open.result
      if (!db.objectStoreNames.contains('data')) { resolve(null); return }
      const tx = db.transaction(['data'], 'readonly')
      const store = tx.objectStore('data')
      const list = store.get('scope-A|list')
      const hist = store.get('scope-A|h|chat-a')
      tx.oncomplete = () => resolve({ list: list.result ?? null, hist: hist.result ?? null })
      tx.onerror = () => resolve(null)
    }
  }))
  let stored = null
  for (let i = 0; i < 100; i++) {
    stored = await readIdb()
    if (stored?.list && stored?.hist) break
    await sleep(50)
  }
  assert.ok(stored?.list?.sessions?.some((s) => s.id === 'chat-a'), 'Список не сохранился в IndexedDB')
  assert.ok(stored?.hist?.items?.some((i) => i.text === 'Сохранённый ответ'), 'История не сохранилась в IndexedDB')

  const shell = await page.evaluate(async () => {
    await navigator.serviceWorker.ready
    const script = document.querySelector('script[src]')?.getAttribute('src')
    const css = document.querySelector('link[rel="stylesheet"]')?.getAttribute('href')
    for (let i = 0; i < 120; i++) {
      const cache = await caches.open('omnex-shell-v1')
      const html = await cache.match('/')
      const js = script ? await cache.match(script) : null
      const style = css ? await cache.match(css) : null
      if (html && js && style) return { controller: !!navigator.serviceWorker.controller, script, css, count: (await cache.keys()).length }
      await new Promise((r) => setTimeout(r, 50))
    }
    return null
  })
  assert.ok(shell, 'Service Worker не сохранил HTML, JS и CSS оболочки')
  assert.ok(shell.count >= 3, 'В кэше оболочки слишком мало файлов')

  // 2. Медленная сеть и недоступный сервер: перезагрузка должна показать кэш без ожидания.
  state.slow = true
  state.holdApis = true
  state.noWs = true
  const started = Date.now()
  await page.reload({ waitUntil: 'load', timeout: 15000 })
  await page.getByText('Сохранённый ответ', { exact: true }).waitFor({ timeout: 6000 })
  await page.getByText('Сохранённый чат', { exact: true }).first().waitFor({ timeout: 4000 })
  const elapsed = Date.now() - started
  assert.ok(elapsed < 5000, `Офлайн-запуск ждал сеть слишком долго: ${elapsed} мс`)
  assert.ok(state.held > 0, 'Запросы к API не удерживались — сценарий офлайна не проверен')
  assert.strictEqual(await page.evaluate(() => !!navigator.serviceWorker.controller), true, 'Страница после перезагрузки не под управлением Service Worker')
  assert.equal(await page.getByText('Сохранённый ответ', { exact: true }).isVisible(), true)

  // 3. Совсем без сервера: страница и чат по-прежнему открываются из устройства.
  state.slow = false
  await new Promise((res) => { server.closeAllConnections?.(); server.close(res) })
  const offlineStart = Date.now()
  await page.reload({ waitUntil: 'load', timeout: 10000 })
  await page.getByText('Сохранённый ответ', { exact: true }).waitFor({ timeout: 4000 })
  assert.ok(Date.now() - offlineStart < 4000, 'Без сервера интерфейс не открылся из кэша')
  await page.getByText('Сохранённый чат', { exact: true }).first().waitFor({ timeout: 2000 })

  assert.deepStrictEqual(errors, [], `Ошибки страницы: ${errors.join(', ')}`)
  console.log(`offline launch: оболочка и история открыты из кэша за ${elapsed} мс при медленной сети и без сервера`)
} catch (e) {
  console.error('offline launch: ОШИБКА', e)
  exitCode = 1
} finally {
  state.release()
  await browser.close().catch(() => {})
  await new Promise((res) => { try { server.closeAllConnections?.(); server.close(res) } catch { res() } })
  await rm(outDir, { recursive: true, force: true }).catch(() => {})
  process.exit(exitCode)
}
