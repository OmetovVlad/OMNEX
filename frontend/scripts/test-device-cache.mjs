// Браузерная регрессия локального кэша чатов (IndexedDB + store) на синтетических данных.
// Запуск: из папки frontend — `node scripts/test-device-cache.mjs`.
// Собственный vite (configFile:false, __BUILD_ID__) на 127.0.0.1:свободный порт,
// Chromium 390x844 в изолированном контексте, моки /api и WebSocket, без реального сервера.
// Дополнительно: опасные id разрешений с миграцией v1→v2, resync после удалений на сервере,
// настройки кеша через updateCacheSettings, web-режим без Telegram (hello сразу при соединении),
// запоздалый /me после выхода, потеря сети с повтором по событию online и межвкладочный выход.
import assert from 'node:assert/strict'
import net from 'node:net'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright-core'
import { createServer } from 'vite'

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const MEDIA_KEY = `omnex-media:${'ab'.repeat(32)}`
// Реальный id разрешения с токеном внутри: на диск токен не должен попасть ни в token, ни в id.
const DANGER_ID = 'child:turn:perm:tok-secret'
const LEGACY_MEDIA_SRC = 'https://media.invalid/x.png'

const sess = (id, title) => ({ id, title, cwd: 'D:/Projects/Test', updated: Date.now(), created: null, branch: null, running: false })
const text = (id, t) => ({ kind: 'text', id, text: t })
const permission = (id, token) => ({
  kind: 'permission', id, token, tool: 'Bash', input: {}, tool_use_id: null, title: null,
  reason: null, description: null, can_always: false, state: 'pending',
})
const snapshot = (sid, hist, cache) => ({
  type: 'snapshot', sid, cwd: 'D:/Projects/Test', engine: 'claude', seq: 7,
  prefs: { model: null, mode: 'default', effort: null },
  state: { running: false, queued: 0, model: null, started: null },
  items: hist ? hist.items : [],
  ...(cache === undefined ? {} : { cache }),
})

function createSim() {
  return {
    scope: 'scope-A', // chatCacheScope входа; null — старый сервер
    listVersion: 'list-v1',
    sessions: [sess('chat-a', 'Первый чат'), sess('chat-b', 'Второй чат')],
    histories: {
      // до записи в IndexedDB токен непустой — на диск он обязан попасть пустым
      'chat-a': { version: 'hA1', previous: 'hA0', items: [permission('perm-1', 'tok-secret'), text('txt-1', 'Ответ ассистента')] },
      'chat-b': { version: 'hB1', previous: '', items: [text('txt-b1', 'История второго чата')] },
    },
    overrides: {}, // одноразовые ответы на subscribe
    deltas: [], // очередь дельт для ?sync=1&since=
    mediaSrc: 'https://media.invalid/pixel.png',
    cacheDenied: null,
    holdNext: false, gateReady: null,
    // сеть «лежит»: /api обрываются, новые WebSocket-соединения не устанавливаются
    offline: false,
    // первый /me держится до meRelease — для проверки запоздалого ответа после выхода
    holdMe: false, meGate: null,
    wsConnected: false, lastSocket: null, wsAccepts: 0,
    helloCount: 0, apiCalls: [], wsOps: [], unexpected: [],
  }
}

// web — режим без Telegram (window.Telegram не объявляем вовсе); presetScope — сохранённый scope входа;
// ctx — готовый контекст для второй вкладки того же пользователя.
async function newTestPage(browser, sim, { brokenIdb = false, web = false, presetScope = null, ctx = null } = {}) {
  const created = ctx ?? await browser.newContext({ viewport: { width: 390, height: 844 } })
  if (brokenIdb) {
    await created.addInitScript(() => {
      Object.defineProperty(window, 'indexedDB', { configurable: true, get() { throw new Error('IndexedDB недоступна') } })
    })
  }
  if (!web) {
    await created.addInitScript(() => {
      window.Telegram = {
        WebApp: {
          initData: 'test-init-data', isVersionAtLeast: () => true,
          ready() {}, expand() {}, disableVerticalSwipes() {}, setHeaderColor() {}, setBackgroundColor() {}, setBottomBarColor() {},
          BackButton: { show() {}, hide() {}, onClick() {}, offClick() {} },
          HapticFeedback: { notificationOccurred() {}, impactOccurred() {} },
        },
      }
    })
  }
  if (presetScope) {
    // Сохранённая привязка кеша до загрузки модулей: стор стартует уже с auth 'in'
    await created.addInitScript((sc) => {
      try { localStorage.setItem('chatCache:scope:v1', sc) } catch { /* без хранилища тест не идёт */ }
    }, presetScope)
  }
  const page = await created.newPage()
  page.setDefaultTimeout(20000)
  const errors = []
  const external = []
  page.on('pageerror', (e) => errors.push(String(e.message || e)))
  page.on('request', (r) => {
    try {
      const u = new URL(r.url())
      if (u.protocol.startsWith('http') && u.hostname !== '127.0.0.1' && u.hostname !== 'localhost') external.push(r.url())
    } catch { /* прочие схемы */ }
  })

  // Маршруты Playwright проверяются от последнего к первому: внешние адреса обрываем здесь,
  // конкретные /api и тестовая страница объявлены ниже и поэтому имеют приоритет.
  await page.route('**', async (route) => {
    let host = ''
    try { host = new URL(route.request().url()).hostname } catch { /* data: и т.п. */ }
    if (host && host !== '127.0.0.1' && host !== 'localhost') {
      sim.unexpected.push(`external ${route.request().url()}`)
      await route.abort()
      return
    }
    await route.continue()
  })
  await page.route('**/__device_cache_test*', (route) => route.fulfill({ contentType: 'text/html; charset=utf-8', body: '<!doctype html><meta charset="utf-8">' }))

  await page.route('**/api/**', async (route) => {
    const url = new URL(route.request().url())
    const call = { method: route.request().method(), path: url.pathname, search: url.search, done: false }
    sim.apiCalls.push(call)
    if (sim.offline) { await route.abort(); return } // сеть лежит: ответа «сервера» нет вовсе
    let data = {}
    if (call.path === '/api/auth/telegram' || call.path === '/api/auth/me') {
      if (call.path.endsWith('/me') && sim.holdMe) await sim.meGate // медленный /me держим до разблокировки
      data = call.path.endsWith('/me') ? { authenticated: true, totp: false } : { token: 'test-token' }
      if (sim.scope) data.chatCacheScope = sim.scope // отсутствие поля = старый сервер
    } else if (call.path === '/api/auth/logout') {
      data = { ok: true }
    } else if (call.path === '/api/sessions') {
      if (sim.holdNext) { sim.holdNext = false; await sim.gateReady }
      if (!url.searchParams.has('sync')) data = sim.sessions // старый сервер: плоский массив
      else {
        const since = url.searchParams.get('since')
        data = !since || since !== sim.listVersion
          ? { version: sim.listVersion, sessions: sim.sessions }
          : sim.deltas.shift() ?? { version: sim.listVersion, changed: [], removed: [] }
      }
    } else if (call.path === '/api/meta') {
      data = { models: [], efforts: [], modes: [], roots: [], default_model: null, default_mode: 'default' }
    } else if (call.path === '/api/projects' || call.path === '/api/projects/known-folders') {
      data = []
    } else if (call.path === '/api/accounts') {
      data = { accounts: [], defaultAccount: { claude: null, codex: null, api: null } }
    } else if (call.path.startsWith('/api/jobs')) {
      data = { tasks: [], status: { state: 'idle', error: null, at: null }, found: true }
    } else if (call.path === '/api/scenarios') {
      data = { scenarios: [], templates: [], runs: [] }
    } else if (call.path === '/api/activity') {
      data = { agents: [], feed: [] }
    } else {
      sim.unexpected.push(`${call.method} ${call.path}${call.search}`)
    }
    await route.fulfill({ json: data })
    call.done = true
  })

  await page.routeWebSocket('**/api/ws', (ws) => {
    sim.wsAccepts++
    if (sim.offline) { ws.close(); return } // в период обрыва соединение не устанавливается
    sim.lastSocket = ws
    sim.wsConnected = true
    const send = (m) => ws.send(JSON.stringify(m))
    const hello = () => { sim.helloCount++; send({ type: 'hello', running: [] }) }
    if (web) hello() // web-сервер ждёт лишь соединения: hello приходит сразу, без авторизации
    ws.onMessage((raw) => {
      let m
      try { m = JSON.parse(String(raw)) } catch { return }
      sim.wsOps.push(m)
      if (m.op === 'auth') { if (!web) hello(); return } // Telegram-сервер: hello только после авторизации
      if (m.op === 'subscribe') {
        if (sim.cacheDenied === m.sid) {
          sim.cacheDenied = null
          send({ type: 'cache_denied', sid: m.sid, text: 'Чат удалён' })
          return
        }
        const ov = sim.overrides[m.sid]
        if (ov) { delete sim.overrides[m.sid]; send(typeof ov === 'function' ? ov(m) : ov); return }
        const hist = sim.histories[m.sid]
        // блок cache приходит только в ответ на cache-подписку — как у настоящего сервера
        const cache = 'cache' in m
          ? { baseCount: 0, baseVersion: '', version: hist ? hist.version : '', previous: hist ? hist.previous : '', tokens: {} }
          : undefined
        send(snapshot(m.sid, hist, cache))
        return
      }
      if (m.op === 'chat_media') send({ type: 'chat_media', sid: m.sid, key: m.key, src: sim.mediaSrc })
    })
    ws.onClose(() => {
      if (sim.lastSocket === ws) { sim.lastSocket = null; sim.wsConnected = false }
    })
  })

  return { ctx: created, page, errors, external }
}

const poll = async (read, ok, label, timeout = 20000) => {
  const deadline = Date.now() + timeout
  let last
  while (Date.now() < deadline) {
    try {
      last = await read()
      if (ok(last)) return last
    } catch (e) { last = e }
    await sleep(50)
  }
  const shown = last instanceof Error ? last.message : JSON.stringify(last)
  throw new Error(`${label} (последнее значение: ${shown})`)
}

// Состояние store в виде простых данных: предикаты пишутся в Node, без eval и замыканий в странице.
const stateSummary = (page) => page.evaluate(async () => {
  const store = await import('/src/store.ts')
  const st = store.useStore.getState()
  const views = {}
  for (const [sid, v] of Object.entries(st.views)) {
    views[sid] = {
      loaded: !!v.loaded,
      items: (v.items ?? []).map((i) => ({ id: i.id, kind: i.kind, token: typeof i.token === 'string' ? i.token : null })),
    }
  }
  return { auth: st.auth, conn: st.conn, current: st.current ?? null, sessions: st.sessions.map((s) => ({ id: s.id, title: s.title })), views }
})

const waitFor = (page, predicate, arg, label) => poll(() => stateSummary(page), (st) => predicate(st, arg), label)

const idb = (page, name, ...args) => page.evaluate(async ([n, argv]) => {
  const cache = await import('/src/lib/chat-cache.ts')
  return await cache[n](...argv)
}, [name, args])

const waitIdb = (page, name, args, label) => poll(() => idb(page, name, ...args), (v) => v !== null, label)

const storeCall = (page, name, ...args) => page.evaluate(async ([n, argv]) => {
  const store = await import('/src/store.ts')
  await store[n](...argv)
}, [name, args])

const waitOp = (sim, pred, label) => poll(
  async () => sim.wsOps.filter(pred).pop() ?? null, (v) => v !== null, label,
)

const sendWs = async (sim, msg) => {
  await poll(async () => sim.wsConnected && !!sim.lastSocket, Boolean, 'WebSocket не открыт')
  sim.lastSocket.send(JSON.stringify(msg))
}

const login = async (page) => {
  await page.evaluate(async () => {
    const store = await import('/src/store.ts')
    await store.checkAuth()
  })
  await waitFor(page, (st) => st.auth === 'in', null, 'Вход не состоялся')
}

// ---------- запуск ----------
const freePort = await new Promise((res, rej) => {
  const srv = net.createServer()
  srv.once('error', rej)
  srv.listen(0, '127.0.0.1', () => { const { port } = srv.address(); srv.close(() => res(port)) })
})
const server = await createServer({
  configFile: false, root,
  define: { __BUILD_ID__: JSON.stringify('device-cache-test') },
  server: { host: '127.0.0.1', port: freePort, strictPort: true, hmr: false },
  logLevel: 'warn',
})
await server.listen()
const origin = `http://127.0.0.1:${freePort}`
let warmed = false
for (let i = 0; i < 60 && !warmed; i++) {
  try { warmed = (await fetch(`${origin}/src/store.ts`)).ok } catch { /* компилируется */ }
  if (!warmed) await sleep(500)
}
assert.ok(warmed, `Vite не отдал /src/store.ts на ${origin}`)

let browser
let exitCode = 0
const contexts = []
try {
  try { browser = await chromium.launch({ headless: true }) }
  catch { browser = await chromium.launch({ headless: true, channel: 'chrome' }) }

  const sim = createSim()
  const main = await newTestPage(browser, sim)
  contexts.push(main.ctx)
  const page = main.page
  await page.goto(`${origin}/__device_cache_test`)

  // ---------- 1. Первый вход ----------
  await login(page)
  await waitFor(page, (st) => st.sessions.length === 2, null, 'Список сессий не загрузился')
  const telIdx = sim.apiCalls.findIndex((c) => c.path === '/api/auth/telegram')
  const sessIdx = sim.apiCalls.findIndex((c) => c.path === '/api/sessions')
  assert.ok(telIdx >= 0, 'Не было POST /api/auth/telegram')
  assert.ok(sessIdx > telIdx, 'Список сессий запрошен не после входа')
  assert.ok(sim.apiCalls[sessIdx].search.startsWith('?sync=1'), 'Первый список запрошен не через sync=1')
  assert.strictEqual(sim.wsOps.filter((m) => m.op === 'auth').length, 1, 'WS-авторизация ушла не один раз')
  assert.strictEqual(sim.helloCount, 1, 'hello должен прийти ровно один раз, и только после авторизации')
  const list1 = await waitIdb(page, 'readList', [], 'Список не попал в IndexedDB')
  assert.strictEqual(list1.version, 'list-v1')
  assert.deepStrictEqual(list1.sessions.map((s) => s.id).sort(), ['chat-a', 'chat-b'])
  const stats1 = await idb(page, 'cacheStats')
  assert.strictEqual(stats1.available, true)
  assert.ok(stats1.bytes > 0 && stats1.lastSync > 0)

  await storeCall(page, 'select', 'chat-a')
  const sub1 = await waitOp(sim, (m) => m.op === 'subscribe' && m.sid === 'chat-a', 'Подписка на chat-a не ушла')
  assert.deepStrictEqual(sub1.cache, {}, 'Первая подписка ушла с непустым cache')
  const view1 = await waitFor(page, (st) => !!st.views['chat-a']?.loaded, null, 'Первый снимок не загрузился')
  assert.deepStrictEqual(view1.views['chat-a'].items[0], { id: 'perm-1', kind: 'permission', token: 'tok-secret' }, 'Токен разрешения потерян в памяти')
  const hist1 = await waitIdb(page, 'readHistory', ['chat-a'], 'Первая история не записана в IndexedDB')
  assert.strictEqual(hist1.version, 'hA1')
  assert.strictEqual(hist1.items[0].token, '', 'Секрет разрешения попал на диск')

  // ---------- 2. Перезагрузка с шлюзом на ответ списка ----------
  sim.holdNext = true
  sim.gateReady = new Promise((res) => { sim.gateRelease = res })
  const callsBeforeReload = sim.apiCalls.length
  await page.reload()
  await login(page)
  await waitFor(page, (st) => st.sessions.length === 2, null, 'После перезагрузки список не взялся из IndexedDB до ответа сервера')
  // без poll срез мог встать раньше первого запроса списка — ждём его появления и чтения по хешу
  await poll(async () => sim.apiCalls.slice(callsBeforeReload).find((c) => c.path === '/api/sessions') ?? null,
    (v) => v !== null, 'После перезагрузки запрос /api/sessions не ушёл')
  await waitFor(page, (st) => st.current === 'chat-a' && (st.views['chat-a']?.items ?? []).some((i) => i.id === 'txt-1'),
    null, 'История chat-a по хешу не открылась до ответа сервера')
  const sinceReload = sim.apiCalls.slice(callsBeforeReload)
  const held = sinceReload.find((c) => c.path === '/api/sessions')
  assert.ok(held, 'После перезагрузки запрос /api/sessions не ушёл')
  assert.strictEqual(held.done, false, 'До открытия шлюза ответ на список уже пришёл')
  assert.strictEqual(held.search, '?sync=1&since=list-v1', 'Запрос списка после перезагрузки ушёл не с since=list-v1')
  assert.strictEqual(sinceReload.filter((c) => c.path === '/api/sessions').length, 1, 'До открытия шлюза ушёл не один запрос списка')
  sim.deltas = [{ version: 'list-v1', changed: [], removed: [] }]
  sim.gateRelease()
  await poll(async () => held.done, Boolean, 'Ответ на задержанный запрос списка не получен')
  await sleep(1000)
  assert.strictEqual(sim.apiCalls.slice(callsBeforeReload).filter((c) => c.path === '/api/sessions').length, 1, 'После перезагрузки hello не должен повторять загрузку списка')

  sim.overrides['chat-a'] = {
    ...snapshot('chat-a', null, { baseCount: 2, baseVersion: 'hA1', version: 'hA2', previous: 'hA1', tokens: { 'perm-1': 'tok-new' } }),
    items: [text('a3', 'третий')],
  }
  await storeCall(page, 'select', 'chat-a')
  const sub2 = await waitOp(sim, (m) => m.op === 'subscribe' && m.sid === 'chat-a', 'Переподписка на chat-a после перезагрузки не ушла')
  assert.deepStrictEqual(sub2.cache, { count: 2, version: 'hA1', previous: 'hA0' }, 'Переподписка ушла с неверным cache')
  const view2 = await waitFor(page, (st) => (st.views['chat-a']?.items ?? []).length === 3, null, 'Снимок с базой не применился после перезагрузки')
  const items2 = view2.views['chat-a'].items
  assert.ok(items2.some((i) => i.id === 'perm-1' && i.token === 'tok-new'), 'Токен из кэш-блока не применён к permission')
  const hist2 = await poll(async () => idb(page, 'readHistory', 'chat-a'), (h) => h && h.version === 'hA2', 'В IndexedDB не записана версия hA2')
  assert.strictEqual(hist2.items[0].token, '', 'Токен на диске не обнулён')

  // ---------- 3. Несовпадение baseVersion ----------
  const emptySubs = () => sim.wsOps.filter((m) => m.op === 'subscribe' && m.sid === 'chat-a' && JSON.stringify(m.cache) === '{}').length
  const emptyBefore = emptySubs()
  sim.overrides['chat-a'] = {
    ...snapshot('chat-a', null, { baseCount: 2, baseVersion: 'НЕВЕРНО', version: 'hA1', previous: 'hA0', tokens: {} }),
    items: [text('bad', 'битый суффикс')],
  }
  await storeCall(page, 'resyncChatCache')
  await poll(async () => emptySubs(), (n) => n >= emptyBefore + 2, 'После несовпадения baseVersion не пришёл повторный subscribe с пустым cache')
  assert.strictEqual(emptySubs(), emptyBefore + 2, 'Лишние подписки с пустым cache')
  const view3 = await waitFor(page, (st) => {
    const it = st.views['chat-a']?.items ?? []
    return it.length === 2 && it.every((i) => i.id !== 'bad')
  }, null, 'Битый суффикс попал в views или полный снимок не применился')
  assert.deepStrictEqual(view3.views['chat-a'].items.map((i) => i.id), ['perm-1', 'txt-1'])
  const hist3 = await poll(async () => idb(page, 'readHistory', 'chat-a'), (h) => h && h.version === 'hA1', 'В IndexedDB записался битый суффикс вместо полного снимка')
  assert.ok(!hist3.items.some((i) => i.id === 'bad'), 'Битый суффикс попал в IndexedDB')

  // ---------- 4. Событие после снимка ----------
  await sendWs(sim, { type: 'event', sid: 'chat-a', seq: 8, ev: { op: 'add', item: { kind: 'user', id: 'u-ev', text: 'Событие', images: 0 } } })
  const view4 = await waitFor(page, (st) => (st.views['chat-a']?.items ?? []).some((i) => i.id === 'u-ev'), null, 'Событие после снимка не появилось в views')
  assert.strictEqual(view4.views['chat-a'].items.length, 3)
  const hist4 = await idb(page, 'readHistory', 'chat-a')
  assert.strictEqual(hist4.version, 'hA1')
  assert.ok(!hist4.items.some((i) => i.id === 'u-ev'), 'Событие после снимка записалось в IndexedDB')

  // ---------- 5. Дельта списка ----------
  await storeCall(page, 'select', 'chat-b')
  await waitFor(page, (st) => !!st.views['chat-b']?.loaded, null, 'Чат chat-b не открылся для дельты списка')
  sim.deltas = [{ version: 'list-v2', changed: [sess('chat-c', 'Третий')], removed: ['chat-b'], order: ['chat-c', 'chat-a'] }]
  sim.sessions = [sess('chat-c', 'Третий'), sess('chat-a', 'Первый чат')]
  await sendWs(sim, { type: 'sessions_changed' })
  await waitFor(page, (st) => st.sessions.map((s) => s.id).join(',') === 'chat-c,chat-a', null, 'Порядок сессий после дельты неверен')
  await waitFor(page, (st) => st.current === null, null, 'После удаления текущего чата current не сброшен')
  await waitFor(page, (st) => !(st.views['chat-b']), null, 'Удалённый чат не удалён из views')
  assert.strictEqual(await idb(page, 'readHistory', 'chat-b'), null, 'История удалённого чата не стёрта в IndexedDB')

  // ---------- 6. Медиа ----------
  await page.evaluate(async () => {
    const media = await import('/src/lib/chat-media.ts')
    media.resetChatMedia() // новая подписка ещё не подтверждена снимком
  })
  const mediaBefore = sim.wsOps.filter((m) => m.op === 'chat_media').length
  await page.evaluate(async ({ sid, key }) => {
    const media = await import('/src/lib/chat-media.ts')
    const store = await import('/src/store.ts')
    window.__media = media.loadMedia(sid, key, () => store.requestChatMedia(sid, key))
  }, { sid: 'chat-a', key: MEDIA_KEY })
  await sleep(400)
  assert.strictEqual(sim.wsOps.filter((m) => m.op === 'chat_media').length, mediaBefore, 'Медиа-запрос ушёл до подтверждённой подписки')
  await storeCall(page, 'select', 'chat-a')
  const mediaSrc = await page.evaluate(() => window.__media.promise)
  assert.strictEqual(mediaSrc, sim.mediaSrc, 'Медиа-promise не резолвнулся серверным src')
  assert.strictEqual(sim.wsOps.filter((m) => m.op === 'chat_media').length, mediaBefore + 1, 'Должен быть ровно один пакет chat_media')
  const mediaCached = await poll(async () => idb(page, 'readMedia', 'chat-a', MEDIA_KEY), Boolean, 'Медиа не записано в IndexedDB')
  assert.strictEqual(mediaCached, sim.mediaSrc)
  await page.evaluate(async () => {
    const media = await import('/src/lib/chat-media.ts')
    window.__media.release()
    media.resetChatMedia()
  })
  await page.evaluate(async ({ sid, key }) => {
    const media = await import('/src/lib/chat-media.ts')
    const store = await import('/src/store.ts')
    window.__media2 = media.loadMedia(sid, key, () => store.requestChatMedia(sid, key))
  }, { sid: 'chat-a', key: MEDIA_KEY })
  const mediaSrc2 = await page.evaluate(() => window.__media2.promise)
  assert.strictEqual(mediaSrc2, sim.mediaSrc, 'Повторное медиа не взялось из IndexedDB')
  assert.strictEqual(sim.wsOps.filter((m) => m.op === 'chat_media').length, mediaBefore + 1, 'При повторном медиа зашёл лишний пакет chat_media')
  await page.evaluate(() => window.__media2.release())

  // ---------- 7. cache_denied ----------
  sim.cacheDenied = 'chat-a'
  await storeCall(page, 'select', 'chat-a')
  await waitFor(page, (st) => st.current === null, null, 'После cache_denied текущий чат не закрыт')
  await waitFor(page, (st) => !(st.views['chat-a']), null, 'После cache_denied чат не удалён из views')
  await poll(async () => idb(page, 'readHistory', 'chat-a'), (h) => h === null, 'История не стёрта в IndexedDB после cache_denied')

  // ---------- 8. Выход и разные scope ----------
  await page.evaluate(async () => {
    const cache = await import('/src/lib/chat-cache.ts')
    cache.setCacheScope('scope-B')
    await cache.writeList({ version: 'b-v', sessions: [] })
    cache.setCacheScope('scope-A')
  })
  await storeCall(page, 'logout')
  assert.strictEqual((await stateSummary(page)).auth, 'out', 'После выхода auth не out')
  const afterLogout = await stateSummary(page)
  assert.deepStrictEqual(afterLogout.sessions, [], 'Сессии не очищены при выходе')
  assert.deepStrictEqual(afterLogout.views, {}, 'Views не очищены при выходе')
  const scopeCheck = await page.evaluate(async () => {
    const cache = await import('/src/lib/chat-cache.ts')
    cache.setCacheScope('scope-A')
    let bytesA = -1
    for (let i = 0; i < 200; i++) {
      bytesA = (await cache.cacheStats()).bytes
      if (bytesA === 0) break
      await new Promise((r) => setTimeout(r, 50))
    }
    const listA = await cache.readList()
    cache.setCacheScope('scope-B')
    const listB = await cache.readList()
    cache.setCacheScope(null)
    return { bytesA, listA, versionB: listB ? listB.version : null }
  })
  assert.strictEqual(scopeCheck.bytesA, 0, 'Кеш своего scope не очищен при выходе')
  assert.strictEqual(scopeCheck.listA, null, 'readList своего scope не null после выхода')
  assert.strictEqual(scopeCheck.versionB, 'b-v', 'Чужие данные другого scope повреждены при выходе')

  // ---------- 9. Старый сервер (scope = null) ----------
  const sim8 = createSim()
  sim8.scope = null
  const oldPage = await newTestPage(browser, sim8)
  contexts.push(oldPage.ctx)
  await oldPage.page.goto(`${origin}/__device_cache_test`)
  await login(oldPage.page)
  await waitFor(oldPage.page, (st) => st.sessions.length === 2, null, 'На старом сервере список не загрузился')
  assert.ok(sim8.apiCalls.some((c) => c.path === '/api/auth/telegram'), 'На старом сервере не было Telegram-входа')
  assert.ok(sim8.apiCalls.some((c) => c.path === '/api/sessions' && !c.search.includes('sync')), 'На старом сервере список запрошен не без sync')
  assert.strictEqual(sim8.apiCalls.filter((c) => c.path === '/api/sessions' && c.search.includes('sync')).length, 0, 'На старом сервере список запрошен с sync=1')
  await storeCall(oldPage.page, 'select', 'chat-a')
  await waitFor(oldPage.page, (st) => !!st.views['chat-a']?.loaded, null, 'На старом сервере снимок не загрузился')
  const sub8 = await waitOp(sim8, (m) => m.op === 'subscribe' && m.sid === 'chat-a', 'На старом сервере подписка не ушла')
  assert.strictEqual(Object.prototype.hasOwnProperty.call(sub8, 'cache'), false, 'На старом сервере подписка ушла с полем cache')
  await sleep(200)
  assert.strictEqual(await idb(oldPage.page, 'readList'), null, 'На старом сервере список попал в IndexedDB')
  assert.deepStrictEqual(oldPage.errors, [], `Ошибки страницы (старый сервер): ${oldPage.errors.join(', ')}`)

  // ---------- 10. IndexedDB недоступна ----------
  const sim9 = createSim()
  const ndbPage = await newTestPage(browser, sim9, { brokenIdb: true })
  contexts.push(ndbPage.ctx)
  await ndbPage.page.goto(`${origin}/__device_cache_test`)
  await login(ndbPage.page)
  await waitFor(ndbPage.page, (st) => st.sessions.length === 2, null, 'Без IndexedDB список не загрузился')
  const stats9 = await idb(ndbPage.page, 'cacheStats')
  assert.strictEqual(stats9.available, false, 'cacheStats.available не false без IndexedDB')
  assert.deepStrictEqual(ndbPage.errors, [], `Ошибки страницы (без IndexedDB): ${ndbPage.errors.join(', ')}`)

  // ---------- 11. Опасный id разрешения: диск, миграция v1 → v2, восстановление после reload ----------
  const simA = createSim()
  simA.histories['chat-a'] = { version: 'hT0', previous: '', items: [permission(DANGER_ID, 'tok-secret'), text('txt-t1', 'Обычный ответ')] }
  const pa = await newTestPage(browser, simA)
  contexts.push(pa.ctx)
  await pa.page.goto(`${origin}/__device_cache_test`)
  // запись старой схемы создаём до первого обращения приложения: открывается уже второй версией,
  // то есть миграция обязана вычистить опасный id даже при пустом token и не тронуть остальное
  await pa.page.evaluate(({ dangerId, mediaSrc }) => new Promise((resolve, reject) => {
    const req = indexedDB.open('omnex-chat-cache', 1)
    req.onupgradeneeded = () => { req.result.createObjectStore('meta'); req.result.createObjectStore('data') }
    req.onerror = () => reject(req.error)
    req.onsuccess = () => {
      const db = req.result
      const rec = { version: 'v1', previous: '', items: [{ kind: 'permission', id: dangerId, token: '', tool: 'Bash' }] }
      const tx = db.transaction(['meta', 'data'], 'readwrite')
      tx.objectStore('data').put(rec, 'legacy|h|old')
      tx.objectStore('meta').put({ kind: 'history', sid: 'old', bytes: 1, at: Date.now() }, 'legacy|h|old')
      tx.objectStore('data').put(mediaSrc, 'legacy|m|old|k')
      tx.objectStore('meta').put({ kind: 'media', sid: 'old', bytes: mediaSrc.length, at: Date.now() }, 'legacy|m|old|k')
      tx.oncomplete = () => { db.close(); resolve(true) }
      tx.onerror = () => reject(tx.error)
    }
  }), { dangerId: DANGER_ID, mediaSrc: LEGACY_MEDIA_SRC })
  await login(pa.page)
  await waitFor(pa.page, (st) => st.sessions.length === 2, null, 'На странице миграции список не загрузился')
  const legacy = await pa.page.evaluate(() => new Promise((resolve, reject) => {
    const req = indexedDB.open('omnex-chat-cache') // текущая версия: миграция уже прошла
    req.onerror = () => reject(req.error)
    req.onsuccess = () => {
      const db = req.result
      const tx = db.transaction(['data'], 'readonly')
      const rec = tx.objectStore('data').get('legacy|h|old')
      const media = tx.objectStore('data').get('legacy|m|old|k')
      rec.onsuccess = () => {
        media.onsuccess = () => { db.close(); resolve({ rec: rec.result ?? null, media: media.result ?? null }) }
      }
      media.onerror = () => reject(media.error)
    }
  }))
  assert.ok(legacy.rec, 'Запись v1 пропала вместо миграции')
  assert.ok(!JSON.stringify(legacy.rec).includes('tok-secret'), 'Токен из записи v1 пережил миграцию')
  assert.ok(!legacy.rec.items[0].id.includes('perm:'), 'Опасный id из записи v1 пережил миграцию')
  assert.strictEqual(legacy.media, LEGACY_MEDIA_SRC, 'Миграция тронула медиа чужого scope')
  assert.notEqual(await idb(pa.page, 'readList'), null, 'Миграция повредила кеш списка')

  await storeCall(pa.page, 'select', 'chat-a')
  const viewA = await waitFor(pa.page, (st) => !!st.views['chat-a']?.loaded, null, 'Чат с опасным id не открылся')
  assert.ok(viewA.views['chat-a'].items.some((i) => i.id === DANGER_ID && i.token === 'tok-secret'), 'Живой снимок потерял id или токен разрешения')
  const histA = await poll(async () => idb(pa.page, 'readHistory', 'chat-a'), (h) => h && h.version === 'hT0', 'Первая история с опасным id не записана')
  assert.ok(!JSON.stringify(histA).includes('tok-secret'), 'Токен или id с токеном попали на диск')
  assert.strictEqual(histA.items[0].id, 'cached-permission:0', 'Опасный id на диске заменён не маркером позиции')

  // после reload сервер присылает tokens по исходному id и permissionIds по позициям:
  // в памяти для patch обязан восстановиться настоящий id вместе с токеном
  simA.overrides['chat-a'] = (m) => ({
    ...snapshot('chat-a', null, {
      baseCount: typeof m.cache?.count === 'number' ? m.cache.count : 0,
      baseVersion: typeof m.cache?.version === 'string' ? m.cache.version : '',
      version: 'hT1', previous: 'hT0',
      tokens: { [DANGER_ID]: 'tok-secret' },
      permissionIds: { '0': DANGER_ID },
    }),
    items: [text('txt-t2', 'Суффикс поверх маркеров')],
  })
  // Чат после reload выбирается сам по хешу: явный повторный select съел бы override вторым полным снимком.
  const opsBeforeReloadA = simA.wsOps.length
  await pa.page.reload()
  await login(pa.page)
  await waitFor(pa.page, (st) => st.sessions.length === 2, null, 'После reload список не загрузился')
  const subA = await poll(async () => simA.wsOps.slice(opsBeforeReloadA).find((m) => m.op === 'subscribe' && m.sid === 'chat-a') ?? null,
    (v) => v !== null, 'Подписка после reload не ушла')
  assert.strictEqual(subA.cache?.version, 'hT0', 'После reload подписка ушла не с базой hT0')
  await waitFor(pa.page, (st) => {
    const it = st.views['chat-a']?.items ?? []
    return it.some((i) => i.id === DANGER_ID && i.token === 'tok-secret') && it.some((i) => i.id === 'txt-t2')
  }, null, 'Исходные id и токен не восстановлены после reload либо суффикс не применён')
  const histA2 = await poll(async () => idb(pa.page, 'readHistory', 'chat-a'), (h) => h && h.version === 'hT1', 'Версия hT1 не записана после reload')
  assert.ok(!JSON.stringify(histA2).includes('tok-secret'), 'Токен снова просочился на диск после восстановления')

  // ---------- 12. Снимок в IDB после событий и running:false, а не перезапись на каждое событие ----------
  const prefixSubs = () => simA.wsOps.filter((m) => m.op === 'subscribe' && m.sid === 'chat-a' && m.cache && m.cache.count > 0).length
  const subsBefore12 = prefixSubs()
  await sendWs(simA, { type: 'event', sid: 'chat-a', seq: 8, ev: { op: 'add', item: { kind: 'user', id: 'u-ev8', text: 'Событие восемь', images: 0 } } })
  await sendWs(simA, { type: 'event', sid: 'chat-a', seq: 9, ev: { op: 'add', item: { kind: 'user', id: 'u-ev9', text: 'Событие девять', images: 0 } } })
  await waitFor(pa.page, (st) => {
    const it = st.views['chat-a']?.items ?? []
    return it.some((i) => i.id === 'u-ev8') && it.some((i) => i.id === 'u-ev9')
  }, null, 'События после восстанавливающегося снимка не применены')
  await sleep(300)
  assert.strictEqual(prefixSubs(), subsBefore12, 'На каждое событие ушёл лишний subscribe с префиксом')
  assert.strictEqual((await idb(pa.page, 'readHistory', 'chat-a')).version, 'hT1', 'События перезаписали историю в IndexedDB')
  simA.overrides['chat-a'] = (m) => ({
    ...snapshot('chat-a', null, {
      baseCount: typeof m.cache?.count === 'number' ? m.cache.count : 0,
      baseVersion: typeof m.cache?.version === 'string' ? m.cache.version : '',
      version: 'hT2', previous: 'hT1', tokens: {}, permissionIds: {},
    }),
    items: [text('fin', 'Финальный снимок')],
  })
  await sendWs(simA, { type: 'status', sid: 'chat-a', running: false })
  // старый subscribe с префиксом уже был до событий: берём именно новый и его версию базы
  const newPref = () => {
    const arr = simA.wsOps.filter((m) => m.op === 'subscribe' && m.sid === 'chat-a' && m.cache && m.cache.count > 0)
    return arr.length > subsBefore12 ? arr[arr.length - 1] : null
  }
  const subPref = await poll(newPref, (v) => v !== null, 'После running:false subscribe с префиксом не ушёл')
  assert.strictEqual(subPref.cache.version, 'hT1', 'Новый subscribe с префиксом ушёл не с базой hT1')
  assert.strictEqual(prefixSubs(), subsBefore12 + 1, 'После running:false subscribe с префиксом ушёл не один раз')
  await waitFor(pa.page, (st) => (st.views['chat-a']?.items ?? []).some((i) => i.id === 'fin'), null, 'Снимок после running:false не применён')
  await poll(async () => idb(pa.page, 'readHistory', 'chat-a'), (h) => h && h.version === 'hT2', 'Снимок после running:false не обновил IndexedDB')
  await sleep(300)
  assert.strictEqual(prefixSubs(), subsBefore12 + 1, 'После снимка ушёл лишний повторный subscribe')
  assert.strictEqual((await idb(pa.page, 'readHistory', 'chat-a')).version, 'hT2', 'IndexedDB перезаписан лишним разом')

  // ---------- 13. Ручной resync после удаления другого чата на сервере ----------
  const simC = createSim()
  simC.sessions = [sess('chat-a', 'Первый чат'), sess('chat-b', 'Второй чат'), sess('chat-c', 'Третий чат')]
  simC.histories['chat-c'] = { version: 'hC1', previous: '', items: [text('txt-c1', 'История третьего чата')] }
  const pc = await newTestPage(browser, simC)
  contexts.push(pc.ctx)
  await pc.page.goto(`${origin}/__device_cache_test`)
  await login(pc.page)
  await waitFor(pc.page, (st) => st.sessions.length === 3, null, 'Список из трёх чатов не загрузился')
  await pc.page.evaluate(async ({ key, src }) => {
    const cache = await import('/src/lib/chat-cache.ts')
    await cache.writeMedia('chat-a', key, src)
    await cache.writeMedia('chat-b', key, src)
  }, { key: MEDIA_KEY, src: simC.mediaSrc })
  await poll(async () => idb(pc.page, 'readMedia', 'chat-a', MEDIA_KEY), Boolean, 'Картинка chat-a не записана')
  // chat-a открываем по-настоящему: его история обязана лечь в IndexedDB, иначе удалять нечего
  await storeCall(pc.page, 'select', 'chat-a')
  await waitFor(pc.page, (st) => !!st.views['chat-a']?.loaded, null, 'Чат chat-a не открылся для кеша')
  await poll(async () => idb(pc.page, 'readHistory', 'chat-a'), (h) => h && h.version === 'hA1', 'История chat-a не записана')
  await storeCall(pc.page, 'select', 'chat-b')
  const histCb = await waitIdb(pc.page, 'readHistory', ['chat-b'], 'История chat-b не записана')
  assert.strictEqual(histCb.version, 'hB1')
  // сервер удалил chat-a: ручной resync сносит его историю и медиа, остальные чаты и текущий целы
  simC.sessions = [sess('chat-b', 'Второй чат'), sess('chat-c', 'Третий чат')]
  delete simC.histories['chat-a']
  await storeCall(pc.page, 'resyncChatCache')
  await poll(async () => idb(pc.page, 'readHistory', 'chat-a'), (h) => h === null, 'Resync не стёр историю удалённого на сервере чата')
  await poll(async () => idb(pc.page, 'readMedia', 'chat-a', MEDIA_KEY), (v) => v === null, 'Resync не стёр медиа удалённого чата')
  await waitFor(pc.page, (st) => st.current === 'chat-b', null, 'Resync закрыл текущий чат без причины')
  assert.ok(await idb(pc.page, 'readHistory', 'chat-b'), 'Resync стёр историю сохранившегося чата')
  assert.strictEqual(await idb(pc.page, 'readMedia', 'chat-b', MEDIA_KEY), simC.mediaSrc, 'Resync стёр медиа сохранившегося чата')
  // удаление текущего: resync закрывает чат и стирает его кеш
  simC.sessions = [sess('chat-c', 'Третий чат')]
  await storeCall(pc.page, 'resyncChatCache')
  await waitFor(pc.page, (st) => st.current === null, null, 'Удаление текущего чата не закрыло его')
  await poll(async () => idb(pc.page, 'readHistory', 'chat-b'), (h) => h === null, 'Кеш удалённого текущего чата не стёрт')
  await poll(async () => idb(pc.page, 'readMedia', 'chat-b', MEDIA_KEY), (v) => v === null, 'Медиа удалённого текущего чата не стёрто')
  const stateC = await waitFor(pc.page, (st) => st.sessions.map((s) => s.id).join(',') === 'chat-c', null, 'Список после второго resync неверен')
  assert.ok(!stateC.views['chat-b'], 'Views удалённого чата не очищены')

  // ---------- 14. Настройки кеша: выключение, включение, ручная очистка ----------
  const simD = createSim()
  const pd = await newTestPage(browser, simD)
  contexts.push(pd.ctx)
  await pd.page.goto(`${origin}/__device_cache_test`)
  await login(pd.page)
  await waitFor(pd.page, (st) => st.sessions.length === 2, null, 'Для теста настроек список не загрузился')
  await poll(async () => pd.page.evaluate(() => localStorage.getItem('chatCache:boot:v1')), (v) => !!v, 'boot-снимок не записан в localStorage')
  const storageKeys = () => pd.page.evaluate(() => ({
    boot: localStorage.getItem('chatCache:boot:v1'),
    scope: localStorage.getItem('chatCache:scope:v1'),
    settings: localStorage.getItem('chatCache:settings:v1'),
  }))
  assert.strictEqual((await storageKeys()).scope, 'scope-A', 'Scope входа не привязан к хранилищу')
  await pd.page.evaluate(async () => {
    const cache = await import('/src/lib/chat-cache.ts')
    await cache.updateCacheSettings({ enabled: false })
  })
  const afterOff = await storageKeys()
  assert.strictEqual(afterOff.boot, null, 'Выключение кеша не стёрло boot из localStorage')
  assert.strictEqual(afterOff.scope, null, 'Выключение кеша не стёрло scope из localStorage')
  assert.notStrictEqual(afterOff.settings, null, 'Выключение кеша потеряло сами настройки')
  await waitFor(pd.page, (st) => st.auth === 'in' && st.sessions.length === 2, null, 'Выключение кеша сломало авторизацию')
  // повторное включение возвращает привязку scope текущего входа
  await pd.page.evaluate(async () => {
    const cache = await import('/src/lib/chat-cache.ts')
    await cache.updateCacheSettings({ enabled: true })
  })
  await poll(async () => pd.page.evaluate(() => localStorage.getItem('chatCache:scope:v1')), (v) => v === 'scope-A',
    'Повторное включение не вернуло scope')
  // при включённом кеше записи снова проходят: ручная очистка обязана стереть их под ноль
  await pd.page.evaluate(async () => {
    const cache = await import('/src/lib/chat-cache.ts')
    await cache.writeList({ version: 'after-enable', sessions: [] })
  })
  await poll(async () => (await idb(pd.page, 'cacheStats')).bytes > 0, Boolean, 'Повторное включение не восстановило запись на диск')
  // ручная очистка: данных нет, boot стёрт, вход цела
  await pd.page.evaluate(async () => {
    const cache = await import('/src/lib/chat-cache.ts')
    await cache.clearCache()
  })
  await poll(async () => {
    const stats = await idb(pd.page, 'cacheStats')
    return { bytes: stats.bytes, boot: await pd.page.evaluate(() => localStorage.getItem('chatCache:boot:v1')) }
  }, (v) => v.bytes === 0 && v.boot === null, 'Ручная очистка не освободила данные')
  // выход и повторный вход с выключенным кешем: обычный список, диска не касаются
  await storeCall(pd.page, 'logout')
  await waitFor(pd.page, (st) => st.auth === 'out', null, 'Выход не состоялся')
  await pd.page.evaluate(async () => {
    const cache = await import('/src/lib/chat-cache.ts')
    await cache.updateCacheSettings({ enabled: false })
  })
  await login(pd.page)
  await waitFor(pd.page, (st) => st.sessions.length === 2, null, 'Повторный вход с выключенным кешем не загрузил список')
  const statsD = await idb(pd.page, 'cacheStats')
  assert.strictEqual(statsD.available, true)
  assert.strictEqual(statsD.bytes, 0, 'При выключенном кеше данные остались на диске')
  assert.strictEqual(await idb(pd.page, 'readList'), null, 'При выключенном кеше список читается с диска')
  assert.strictEqual(await pd.page.evaluate(() => localStorage.getItem('chatCache:scope:v1')), null,
    'При выключенном кеше scope сохранился в localStorage')
  const lastSessD = [...simD.apiCalls].reverse().find((c) => c.path === '/api/sessions')
  assert.ok(lastSessD && lastSessD.search === '', `Вход с выключенным кешем пошёл не обычным списком (query: ${lastSessD?.search})`)

  // ---------- 15. Web: медленный /me при сохранённом scope; выход и поздний ответ вход не возвращают ----------
  const simE = createSim()
  simE.holdMe = true
  simE.meGate = new Promise((res) => { simE.meRelease = res })
  const pe = await newTestPage(browser, simE, { web: true, presetScope: 'scope-A' })
  contexts.push(pe.ctx)
  await pe.page.goto(`${origin}/__device_cache_test`)
  // проверка входа запущена, /me держится шлюзом: выходим, не дожидаясь ответа сервера
  await pe.page.evaluate(async () => {
    const store = await import('/src/store.ts')
    window.__meCheck = store.checkAuth() // обещание ждём только после выхода: /me ответит позже
  })
  await poll(async () => simE.apiCalls.some((c) => c.path === '/api/auth/me'), Boolean, '/me не был запрошен')
  await storeCall(pe.page, 'logout')
  await waitFor(pe.page, (st) => st.auth === 'out', null, 'Выход до ответа /me не состоялся')
  assert.strictEqual(await pe.page.evaluate(() => localStorage.getItem('chatCache:boot:v1')), null, 'Выход оставил boot-снимок в localStorage')
  assert.strictEqual(await pe.page.evaluate(() => localStorage.getItem('chatCache:signal:v1')), null, 'Выход оставил межвкладочный сигнал в localStorage')
  simE.meRelease()
  await pe.page.evaluate(() => window.__meCheck) // проверка входа завершилась вместе с поздним ответом
  const stE = await stateSummary(pe.page)
  assert.strictEqual(stE.auth, 'out', 'Поздний /me восстановил вход после выхода')
  assert.deepStrictEqual(stE.sessions, [], 'После позднего /me сессии снова появились')
  assert.deepStrictEqual(stE.views, {}, 'После позднего /me views снова появились')
  assert.strictEqual(await pe.page.evaluate(() => localStorage.getItem('chatCache:scope:v1')), null,
    'Поздний /me вернул сохранённый scope входа')

  // ---------- 16. Web без сети: событие online повторяет /me и список, догружает открытую историю ----------
  const simF = createSim()
  simF.histories['chat-a'] = { version: 'hA1', previous: '', items: [text('t1', 'История первого чата')] }
  const pf = await newTestPage(browser, simF, { web: true })
  contexts.push(pf.ctx)
  // Хеш с открытым чатом: офлайн-перезапуск обязана показать локальную историю по нему
  await pf.page.goto(`${origin}/__device_cache_test#/s/chat-a`)
  await login(pf.page)
  await waitFor(pf.page, (st) => st.sessions.length === 2, null, 'В web-режиме список не загрузился')
  await poll(async () => simF.helloCount, (n) => n >= 1, 'В web-режиме hello не пришёл при соединении')
  assert.strictEqual(simF.helloCount, 1, 'В web-режиме hello должен прийти ровно один раз и сразу при соединении')
  assert.strictEqual(simF.wsOps.filter((m) => m.op === 'auth').length, 0, 'В web-режиме WS-авторизация не нужна')
  await storeCall(pf.page, 'select', 'chat-a')
  await waitFor(pf.page, (st) => !!st.views['chat-a']?.loaded, null, 'Открытая история в web-режиме не загрузилась')
  const histF = await waitIdb(pf.page, 'readHistory', ['chat-a'], 'История web-чата не записана')
  assert.strictEqual(histF.version, 'hA1')
  // сеть падает: API обрываются, sockets не устанавливаются; офлайн-перезапуск показывает локальную копию
  simF.offline = true
  simF.lastSocket?.close()
  await waitFor(pf.page, (st) => st.conn !== 'online', null, 'Потеря соединения не отражена в состоянии')
  const callsOffline = simF.apiCalls.length
  await pf.page.reload()
  await pf.page.evaluate(async () => {
    const store = await import('/src/store.ts')
    store.checkAuth() // офлайн-старт: /me отобьётся, вход останется сохранённым
  })
  await waitFor(pf.page, (st) => st.sessions.length === 2, null, 'Офлайн-старт не показал сохранённый список')
  await waitFor(pf.page, (st) => (st.views['chat-a']?.items ?? []).some((i) => i.id === 't1'), null,
    'Офлайн-старт не показал текст истории открытого чата по хешу')
  await poll(async () => simF.apiCalls.length > callsOffline, Boolean, 'Офлайн-запросы не происходили')
  assert.ok(simF.apiCalls.slice(callsOffline).some((c) => !c.done), 'Отключённая сеть не отбила ни один запрос')
  // период backoff-повторов офлайн-фазы: ни одного нового соединения с сокетом быть не должно
  const acceptsOffline = simF.wsAccepts
  await sleep(1200)
  assert.strictEqual(simF.wsAccepts, acceptsOffline, 'В период обрыва WebSocket всё-таки соединялся')
  // возврат сети: событие online повторяет /me, затем список с since=list-v1 и открытую историю
  simF.offline = false
  simF.deltas = [{ version: 'list-v2', changed: [sess('chat-d', 'Четвёртый чат')], removed: [] }]
  simF.sessions = [...simF.sessions, sess('chat-d', 'Четвёртый чат')]
  simF.overrides['chat-a'] = (m) => ({
    ...snapshot('chat-a', null, {
      baseCount: typeof m.cache?.count === 'number' ? m.cache.count : 0,
      baseVersion: typeof m.cache?.version === 'string' ? m.cache.version : '',
      version: 'hA2', previous: 'hA1', tokens: {}, permissionIds: {},
    }),
    items: [text('net-item', 'Сообщение, пришедшее после возврата сети')],
  })
  const meBefore16 = simF.apiCalls.filter((c) => c.path === '/api/auth/me').length
  const sinceBefore16 = simF.apiCalls.filter((c) => c.path === '/api/sessions' && c.search.includes('since=list-v1')).length
  await pf.page.evaluate(() => window.dispatchEvent(new Event('online')))
  await poll(async () => simF.apiCalls.filter((c) => c.path === '/api/auth/me').length > meBefore16, Boolean,
    'После возврата сети /me не повторялся', 25000)
  await poll(async () => simF.apiCalls.filter((c) => c.path === '/api/sessions' && c.search.includes('since=list-v1')).length > sinceBefore16, Boolean,
    'После возврата сети список не повторялся с since=list-v1', 25000)
  await waitFor(pf.page, (st) => st.sessions.map((s) => s.id).includes('chat-d'), null, 'Список после возврата сети не обновился')
  await waitFor(pf.page, (st) => (st.views['chat-a']?.items ?? []).some((i) => i.id === 'net-item'), null,
    'Открытая история после возврата сети не обновилась')
  await waitFor(pf.page, (st) => st.conn === 'online', null, 'Соединение после возврата сети не восстановлено')

  // ---------- 17. Завершённый фоновый чат обновляется без смены экрана ----------
  const simG = createSim()
  const pg = await newTestPage(browser, simG)
  contexts.push(pg.ctx)
  await pg.page.goto(`${origin}/__device_cache_test`)
  await login(pg.page)
  await waitFor(pg.page, (st) => st.sessions.length === 2, null, 'Для фонового обновления список не загрузился')
  await storeCall(pg.page, 'select', 'chat-a')
  await poll(async () => idb(pg.page, 'readHistory', 'chat-a'), (h) => h && h.version === 'hA1', 'База chat-a не записана')
  await storeCall(pg.page, 'select', 'chat-b')
  await waitFor(pg.page, (st) => !!st.views['chat-b']?.loaded, null, 'Фоновым стал не тот чат')
  simG.overrides['chat-a'] = (m) => ({
    ...snapshot('chat-a', null, {
      baseCount: typeof m.cache?.count === 'number' ? m.cache.count : 0,
      baseVersion: typeof m.cache?.version === 'string' ? m.cache.version : '',
      version: 'gA2', previous: 'hA1', tokens: {}, permissionIds: {},
    }),
    items: [text('bg-item', 'Сообщение завершившегося фонового чата')],
  })
  const opsBefore17 = simG.wsOps.length
  await sendWs(simG, { type: 'status', sid: 'chat-a', running: false })
  // slice делается внутри каждого опроса: фиксированный срез сразу после status всегда пуст
  await poll(() => simG.wsOps.slice(opsBefore17).find((m) => m.op === 'subscribe' && m.sid === 'chat-a' && m.cache && m.cache.count > 0) ?? null,
    (v) => v !== null, 'Завершение фонового чата не вызвало subscribe с префиксом')
  await poll(() => simG.wsOps.slice(opsBefore17).find((m) => m.op === 'unsubscribe' && m.sid === 'chat-a') ?? null,
    (v) => v !== null, 'Фоновая подписка не закрыта после обновления')
  await poll(async () => idb(pg.page, 'readHistory', 'chat-a'), (h) => h && h.version === 'gA2',
    'Фоновый снимок не обновил IndexedDB')
  assert.strictEqual((await stateSummary(pg.page)).current, 'chat-b', 'Экран сменился на фоновый чат')

  // ---------- 18. Вторая вкладка: выход в одной гасит вход другой, черновики целы ----------
  const simH = createSim()
  const t1 = await newTestPage(browser, simH)
  contexts.push(t1.ctx)
  const t2 = await newTestPage(browser, simH, { ctx: t1.ctx })
  await t1.page.goto(`${origin}/__device_cache_test`)
  await t2.page.goto(`${origin}/__device_cache_test`)
  await login(t1.page)
  await login(t2.page)
  await waitFor(t1.page, (st) => st.sessions.length === 2, null, 'Основная вкладка не вошла')
  await waitFor(t2.page, (st) => st.sessions.length === 2, null, 'Вторая вкладка не вошла')
  await poll(async () => t2.page.evaluate(() => localStorage.getItem('chatCache:boot:v1')), (v) => !!v,
    'boot-снимок второй вкладки не записан в localStorage')
  // Черновик задаём прямо в store второй вкладки: newSession трогает сервер, тест изолированнее
  await t2.page.evaluate(async () => {
    const store = await import('/src/store.ts')
    store.useStore.setState({ drafts: { 'draft-tab': { cwd: 'D:/Projects/Test', title: 'Черновик второй вкладки', updated: Date.now() } } })
  })
  await storeCall(t1.page, 'logout')
  await waitFor(t2.page, (st) => st.auth === 'out', null, 'Вторая вкладка не увидела выход из соседней')
  assert.strictEqual(await t2.page.evaluate(() => localStorage.getItem('chatCache:boot:v1')), null, 'Межвкладочный выход не стёр boot')
  assert.strictEqual(await t2.page.evaluate(() => localStorage.getItem('chatCache:scope:v1')), null, 'Межвкладочный выход не стёр scope')
  const draftsH = await t2.page.evaluate(async () => Object.keys((await import('/src/store.ts')).useStore.getState().drafts))
  assert.deepStrictEqual(draftsH, ['draft-tab'], 'Черновик второй вкладки потерян при межвкладочном выходе')
  assert.strictEqual((await stateSummary(t2.page)).sessions.length, 0, 'Сессии второй вкладки не очищены при межвкладочном выходе')

  // ---------- финальные проверки ----------
  const allowedOps = new Set(['auth', 'subscribe', 'unsubscribe', 'ping', 'chat_media'])
  for (const s of [sim, sim8, sim9, simA, simC, simD, simE, simF, simG, simH]) {
    for (const m of s.wsOps) assert.ok(allowedOps.has(m.op), `Недопустимая WS-операция: ${m.op}`)
    assert.deepStrictEqual(s.unexpected, [], `Неожиданные запросы: ${JSON.stringify(s.unexpected)}`)
  }
  for (const [name, p] of [['основной', main], ['старый сервер', oldPage], ['без IDB', ndbPage],
    ['опасный id', pa], ['ресинк', pc], ['настройки кеша', pd], ['медленный /me', pe], ['возврат сети', pf],
    ['фоновый чат', pg], ['вторая вкладка', t1], ['вторая вкладка 2', t2]]) {
    assert.deepStrictEqual(p.errors, [], `Ошибки страницы (${name}): ${p.errors.join(', ')}`)
    assert.deepStrictEqual(p.external, [], `Внешние запросы (${name}): ${JSON.stringify(p.external)}`)
  }

  console.log('device-cache regression: все сценарии пройдены')
} catch (e) {
  console.error('device-cache regression: ОШИБКА', e)
  exitCode = 1
} finally {
  for (const ctx of contexts) await ctx.close().catch(() => {})
  if (browser) await browser.close().catch(() => {})
  await server.close().catch(() => {})
  process.exit(exitCode)
}
