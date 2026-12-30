// Офлайн-запуск установленного веб-приложения: Service Worker отдаёт оболочку,
// а интерфейс и история чата берутся из IndexedDB, пока сеть недоступна или висит.
// Дополнительно проверяется защита кеша оболочки: открытие /logo.png в вкладке не затирает
// ключ страницы, build.json и /api обходят кэш, старые кеши удаляются при активации,
// свежий index обновления сохраняется и продолжает работать офлайн, а форма входа
// показывает поле 2FA по флагу totp из анонимного /api/auth/me.
// Дополнительно проверяется вход Telegram Mini App: после замены хеша на #/s/<chat> перезагрузка
// подключает SDK из сохранённых параметров запуска и входит через /api/auth/telegram без /api/auth/me.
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
const CACHE_NAME = 'omnex-shell-v2'

const MIME = {
  '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8', '.json': 'application/json; charset=utf-8',
  '.webmanifest': 'application/manifest+json; charset=utf-8',
  '.png': 'image/png', '.ico': 'image/x-icon', '.woff2': 'font/woff2', '.svg': 'image/svg+xml',
}

// ---------- сборка и статический сервер ----------
await build({ root, logLevel: 'warn', build: { outDir, emptyOutDir: true } })
const state = { slow: false, holdApis: false, noWs: false, freshIndex: false, held: 0 }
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
    let body = await readFile(file)
    // Имитация выкладки: с момента включения флага сервер отдаёт новый index с меткой.
    if (state.freshIndex && file.endsWith('index.html')) {
      body = Buffer.from(body.toString('utf8').replace('</body>', '<div id="deploy-mark">release-2</div></body>'), 'utf8')
    }
    res.writeHead(200, { 'Content-Type': MIME[extname(file)] || 'application/octet-stream', 'Cache-Control': 'no-store' })
    res.end(body)
  } catch {
    res.writeHead(404); res.end('not found')
  }
})
let port = 0
await new Promise((res) => server.listen(0, '127.0.0.1', () => { port = server.address().port; res() }))
const listen = () => new Promise((res) => server.listen(port, '127.0.0.1', res))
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

const mainMe = { authenticated: true, totp: false, chatCacheScope: 'scope-A' }

const browser = await chromium.launch({ headless: true }).catch(() => chromium.launch({ headless: true, channel: 'chrome' }))
// Контекст с мок-сервером: me задаёт ответ /api/auth/me, initScript выполняется до загрузки страницы.
async function mockContext(me, initScript) {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 } })
  if (initScript) await context.addInitScript(initScript)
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
    if (path === '/api/auth/me') data = me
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
  return { context, page, errors }
}
let exitCode = 0
let pageRef = null
try {
  const { context, page, errors } = await mockContext(mainMe)
  pageRef = page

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

  const shell = await page.evaluate(async (cacheName) => {
    await navigator.serviceWorker.ready
    const script = document.querySelector('script[src]')?.getAttribute('src')
    const css = document.querySelector('link[rel="stylesheet"]')?.getAttribute('href')
    for (let i = 0; i < 120; i++) {
      const cache = await caches.open(cacheName)
      const html = await cache.match('/')
      const js = script ? await cache.match(script) : null
      const style = css ? await cache.match(css) : null
      if (html && js && style) return { controller: !!navigator.serviceWorker.controller, script, css, count: (await cache.keys()).length }
      await new Promise((r) => setTimeout(r, 50))
    }
    return null
  }, CACHE_NAME)
  assert.ok(shell, 'Service Worker не сохранил HTML, JS и CSS оболочки')
  assert.ok(shell.count >= 3, 'В кэше оболочки слишком мало файлов')

  // 1b. Открытие /logo.png в новой вкладке не должно перезаписывать ключ страницы,
  //     а build.json идёт в сеть мимо кеша Service Worker.
  const pngTab = await context.newPage()
  await pngTab.goto(`${origin}/logo.png`)
  assert.ok(pngTab.url().endsWith('/logo.png'), 'Переход на /logo.png не сработал')
  assert.equal(await pngTab.evaluate(() => document.contentType), 'image/png', '/logo.png открылся не картинкой')
  const indexType = await page.evaluate(async (cacheName) => {
    const cache = await caches.open(cacheName)
    const res = await cache.match('/')
    return res ? res.headers.get('content-type') : null
  }, CACHE_NAME)
  assert.ok(indexType && indexType.includes('text/html'), 'Открытие PNG затёрло ключ страницы в кеше оболочки')
  await pngTab.close()

  const cachedPaths = await page.evaluate(async (cacheName) => {
    const cache = await caches.open(cacheName)
    return (await cache.keys()).map((r) => new URL(r.url).pathname)
  }, CACHE_NAME)
  assert.ok(!cachedPaths.some((p) => p.startsWith('/api/') || p === '/build.json' || p === '/sw.js'),
    `API или build.json попали в кеш оболочки: ${cachedPaths.join(', ')}`)
  const servedBefore = served.length
  const buildStatus = await page.evaluate(() => fetch('/build.json', { cache: 'no-store' }).then((r) => r.status))
  assert.equal(buildStatus, 200, 'build.json не отдался из сети')
  assert.ok(served.slice(servedBefore).includes('/build.json'), 'build.json не обошёл кеш Service Worker')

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

  // 2b. Онлайн-обновление index: новая выкладка появляется, свежий HTML сохраняется в SW,
  //     повторное докэширование (CACHE_URLS после перезагрузки) его не затирает старым ответом.
  state.slow = false
  state.holdApis = false
  state.noWs = false
  state.freshIndex = true
  await page.reload({ waitUntil: 'load', timeout: 15000 })
  await page.locator('#deploy-mark').waitFor({ timeout: 6000 })
  await page.getByText('Сохранённый ответ', { exact: true }).waitFor()
  const readIndex = () => page.evaluate(async (cacheName) => {
    const cache = await caches.open(cacheName)
    const res = await cache.match('/')
    return res ? res.text() : ''
  }, CACHE_NAME)
  assert.ok((await readIndex()).includes('release-2'), 'SW не сохранил свежий index после выкладки')
  // Вторая перезагрузка: страница снова отправляет список файлов worker'у — свежий index остаётся.
  await page.reload({ waitUntil: 'load', timeout: 15000 })
  await page.locator('#deploy-mark').waitFor({ timeout: 6000 })
  assert.ok((await readIndex()).includes('release-2'), 'Повторное докэширование затёрло свежий index старым ответом')
  state.freshIndex = false

  // 3. Совсем без сервера: страница и чат по-прежнему открываются из устройства, уже с новым index.
  state.slow = false
  state.holdApis = true // API снова удерживаются — офлайн-фаза проверяется полностью
  state.noWs = true
  await new Promise((res) => { server.closeAllConnections?.(); server.close(res) })
  const offlineStart = Date.now()
  await page.reload({ waitUntil: 'load', timeout: 10000 })
  await page.getByText('Сохранённый ответ', { exact: true }).waitFor({ timeout: 4000 })
  assert.ok(Date.now() - offlineStart < 4000, 'Без сервера интерфейс не открылся из кэша')
  await page.getByText('Сохранённый чат', { exact: true }).first().waitFor({ timeout: 2000 })
  await page.locator('#deploy-mark').waitFor({ timeout: 2000 })

  // Навигация на /index.html?offline=1#/s/chat-a тоже получает оболочку из кеша (с query и hash).
  await page.goto(`${origin}/index.html?offline=1#/s/chat-a`, { waitUntil: 'load', timeout: 10000 })
  await page.getByText('Сохранённый ответ', { exact: true }).waitFor({ timeout: 4000 })

  assert.deepStrictEqual(errors, [], `Ошибки страницы: ${errors.join(', ')}`)

  // Сервер снова нужен для чистых контекстов: сбрасываем флаги офлайна и поднимаем его заново на том же порту.
  state.holdApis = false
  state.noWs = false
  state.freshIndex = false
  await listen()

  // 4. Старые кеши оболочки удаляются при активации нового Service Worker.
  const legacy = await mockContext(mainMe, () => {
    for (const name of ['omnex-shell-v1', 'omnex-shell-v0']) {
      caches.open(name).then((c) => c.put('/probe', new Response('legacy'))).catch(() => {})
    }
  })
  await legacy.page.goto(`${origin}/#/s/chat-a`)
  await legacy.page.getByText('Сохранённый чат', { exact: true }).first().waitFor()
  let cleaned = false
  for (let i = 0; i < 100; i++) {
    cleaned = await legacy.page.evaluate(async () => !(await caches.has('omnex-shell-v1')) && !(await caches.has('omnex-shell-v0')))
    if (cleaned) break
    await sleep(100)
  }
  assert.ok(cleaned, 'Старый кеш оболочки не удалён при активации')
  assert.ok(await legacy.page.evaluate((cacheName) => caches.has(cacheName), CACHE_NAME), 'Новый кеш оболочки не создан')
  await legacy.context.close()

  // 5. 2FA в отдельном чистом контексте: анонимный /api/auth/me с totp:true и totp:false.
  const anonOn = await mockContext({ authenticated: false, totp: true, chatCacheScope: null })
  await anonOn.page.goto(`${origin}/`)
  await anonOn.page.getByPlaceholder('Логин').waitFor()
  assert.equal(await anonOn.page.getByPlaceholder('Код 2FA').count(), 1,
    'При totp: true в форме входа нет поля кода 2FA')
  await anonOn.context.close()

  const anonOff = await mockContext({ authenticated: false, totp: false, chatCacheScope: null })
  await anonOff.page.goto(`${origin}/`)
  await anonOff.page.getByPlaceholder('Логин').waitFor()
  assert.equal(await anonOff.page.getByPlaceholder('Код 2FA').count(), 0,
    'При totp: false поле кода 2FA не должно появляться')
  await anonOff.context.close()

  // 6. Telegram Mini App: при открытии чата selectFromHash заменяет URL на /#/s/<chat>, поэтому
  //     параметры tgWebApp* исчезают из адреса. Перезагрузка обязана подключить SDK по сохранённым
  //     параметрам запуска (sessionStorage['__telegram__initParams']) и войти через /api/auth/telegram.
  //     Сам SDK подменяется стабом через route: HTML обязан подключил его сам, без addInitScript.
  const TG_STUB = `;(function () {
  var KEY = '__telegram__initParams'
  var params = null
  try {
    var src = location.hash + location.search
    var found = {}
    var re = /(?:^|[?#&])(tgWebApp[A-Za-z]+)=([^&#]*)/g
    var m
    while ((m = re.exec(src))) found[m[1]] = decodeURIComponent(m[2])
    if (found.tgWebAppData) {
      params = found
      try { sessionStorage.setItem(KEY, JSON.stringify(found)) } catch (e) {}
    } else {
      var saved = JSON.parse(sessionStorage.getItem(KEY) || 'null')
      if (saved && typeof saved.tgWebAppData === 'string' && saved.tgWebAppData) params = saved
    }
  } catch (e) { return }
  if (!params) return
  window.Telegram = {
    WebApp: {
      initData: params.tgWebAppData, version: params.tgWebAppVersion || '8.0', colorScheme: 'light',
      ready: function () {}, expand: function () {}, disableVerticalSwipes: function () {},
      isVersionAtLeast: function () { return true },
      setHeaderColor: function () {}, setBackgroundColor: function () {}, setBottomBarColor: function () {},
      BackButton: { show: function () {}, hide: function () {}, onClick: function () {}, offClick: function () {} },
      HapticFeedback: { notificationOccurred: function () {}, impactOccurred: function () {} }
    }
  }
})()`

  const tgCtx = await mockContext(mainMe)
  const sdkLoads = []
  const telegramAuth = []
  let meRequests = 0
  await tgCtx.context.route('https://telegram.org/js/telegram-web-app.js*', async (route) => {
    sdkLoads.push(route.request().url())
    await route.fulfill({ contentType: 'text/javascript; charset=utf-8', body: TG_STUB })
  })
  // page.route приоритетнее context.route, поэтому наши обработчики auth перехватывают запросы раньше мока mockContext
  await tgCtx.page.route('**/api/auth/telegram', async (route) => {
    let initData = null
    try { initData = JSON.parse(route.request().postData() || '{}').init_data } catch { /* тело не JSON */ }
    telegramAuth.push(initData)
    await route.fulfill({ json: { token: 'test-token', chatCacheScope: 'scope-A' } })
  })
  await tgCtx.page.route('**/api/auth/me', async (route) => {
    meRequests++
    await route.fulfill({ json: mainMe })
  })
  await tgCtx.page.goto(`${origin}/?s=chat-a#tgWebAppData=test-init-data&tgWebAppVersion=8.0&tgWebAppPlatform=ios`)
  await tgCtx.page.getByText('Сохранённый ответ', { exact: true }).waitFor()
  assert.equal(tgCtx.page.url(), `${origin}/#/s/chat-a`, 'Хеш не заменился на внутренний адрес чата')
  assert.ok(!/tgWebApp/i.test(tgCtx.page.url()), 'В URL после перехода остались параметры Telegram')
  assert.strictEqual(sdkLoads.length, 1, 'SDK не подключился по параметрам URL до перезагрузки')
  const swReady = await tgCtx.page.evaluate(async () => {
    await navigator.serviceWorker.ready
    for (let i = 0; i < 100 && !navigator.serviceWorker.controller; i++) await new Promise((r) => setTimeout(r, 50))
    return !!navigator.serviceWorker.controller
  })
  assert.ok(swReady, 'Service Worker не готов перед перезагрузкой Telegram-контекста')
  assert.ok(await tgCtx.page.evaluate(() => document.documentElement.classList.contains('tg')), 'Класс html.tg не выставлен до перезагрузки')

  await tgCtx.page.reload({ waitUntil: 'load' })
  await tgCtx.page.getByText('Сохранённый ответ', { exact: true }).waitFor()
  assert.ok(await tgCtx.page.evaluate(() => document.documentElement.classList.contains('tg')), 'После перезагрузки класс html.tg пропал')
  assert.equal(tgCtx.page.url(), `${origin}/#/s/chat-a`, 'URL после перезагрузки неверен')
  assert.deepStrictEqual(telegramAuth, ['test-init-data', 'test-init-data'], 'Ожидались два входа с init_data=test-init-data')
  assert.strictEqual(meRequests, 0, 'При входе через Telegram не должно быть запросов /api/auth/me')
  assert.strictEqual(sdkLoads.length, 2, 'Реальный SDK не был подключён до и/или после перезагрузки')
  assert.deepStrictEqual(tgCtx.errors, [], `Ошибки страницы (Telegram): ${tgCtx.errors.join(', ')}`)
  await tgCtx.context.close()

  // 7. Вне Telegram SDK не подключаем: ни в обычном веб-контексте, ни при битом JSON в хранилище.
  const webCheck = async (label, initScript) => {
    const attempts = []
    const web = await mockContext(mainMe, initScript)
    await web.context.route('https://telegram.org/**', async (route) => {
      attempts.push(route.request().url())
      await route.abort()
    })
    await web.page.goto(`${origin}/#/s/chat-a`)
    await web.page.getByText('Сохранённый чат', { exact: true }).first().waitFor()
    assert.strictEqual(attempts.length, 0, `${label}: HTML подключил Telegram SDK без параметров запуска`)
    assert.ok(!await web.page.evaluate(() => document.documentElement.classList.contains('tg')), `${label}: класс html.tg выставлен вне Telegram`)
    await web.context.close()
  }
  await webCheck('Обычный веб-контекст')
  await webCheck('Битый JSON в sessionStorage', () => {
    try { sessionStorage.setItem('__telegram__initParams', '{битый json') } catch { /* без хранилища тест не идёт */ }
  })

  console.log(`offline launch: оболочка и история открыты из кэша за ${elapsed} мс при медленной сети и без сервера; защита кеша, обновление index, 2FA и Telegram Mini App проверены`)
} catch (e) {
  console.error('offline launch: ОШИБКА', e)
  // Короткая диагностика: что сейчас на экране, чтобы понять, где сломался интерфейс.
  try {
    const body = await pageRef.evaluate(() => document.body.innerText.slice(0, 300))
    console.error('offline launch: содержимое страницы:', JSON.stringify(body))
  } catch { /* страница могла уже закрыться */ }
  exitCode = 1
} finally {
  state.release()
  await browser.close().catch(() => {})
  await new Promise((res) => { try { server.closeAllConnections?.(); server.close(res) } catch { res() } })
  await rm(outDir, { recursive: true, force: true }).catch(() => {})
  process.exit(exitCode)
}