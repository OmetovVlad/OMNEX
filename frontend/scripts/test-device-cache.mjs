// Браузерная регрессия локального кэша чатов (IndexedDB + store) на синтетических данных.
// Запуск: из папки frontend — `node scripts/test-device-cache.mjs`.
// Собственный vite (configFile:false, __BUILD_ID__) на 127.0.0.1:свободный порт,
// Chromium 390x844 в изолированном контексте, моки /api и WebSocket, без реального сервера.
import assert from 'node:assert/strict'
import net from 'node:net'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright-core'
import { createServer } from 'vite'

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const MEDIA_KEY = `omnex-media:${'ab'.repeat(32)}`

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
    wsConnected: false, lastSocket: null,
    helloCount: 0, apiCalls: [], wsOps: [], unexpected: [],
  }
}

async function newTestPage(browser, sim, { brokenIdb = false } = {}) {
  const ctx = await browser.newContext({ viewport: { width: 390, height: 844 } })
  if (brokenIdb) {
    await ctx.addInitScript(() => {
      Object.defineProperty(window, 'indexedDB', { configurable: true, get() { throw new Error('IndexedDB недоступна') } })
    })
  }
  await ctx.addInitScript(() => {
    window.Telegram = {
      WebApp: {
        initData: 'test-init-data', isVersionAtLeast: () => true,
        ready() {}, expand() {}, disableVerticalSwipes() {}, setHeaderColor() {}, setBackgroundColor() {}, setBottomBarColor() {},
        BackButton: { show() {}, hide() {}, onClick() {}, offClick() {} },
        HapticFeedback: { notificationOccurred() {}, impactOccurred() {} },
      },
    }
  })
  const page = await ctx.newPage()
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
    let data = {}
    if (call.path === '/api/auth/telegram' || call.path === '/api/auth/me') {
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
    sim.lastSocket = ws
    sim.wsConnected = true
    const send = (m) => ws.send(JSON.stringify(m))
    const hello = () => { sim.helloCount++; send({ type: 'hello', running: [] }) }
    ws.onMessage((raw) => {
      let m
      try { m = JSON.parse(String(raw)) } catch { return }
      sim.wsOps.push(m)
      if (m.op === 'auth') { hello(); return } // как сервер: hello только после авторизации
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

  return { ctx, page, errors, external }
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
  return { auth: st.auth, current: st.current ?? null, sessions: st.sessions.map((s) => ({ id: s.id, title: s.title })), views }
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
  const sinceReload = sim.apiCalls.slice(callsBeforeReload)
  const held = sinceReload.find((c) => c.path === '/api/sessions')
  assert.ok(held, 'После перезагрузки запрос /api/sessions не ушёл')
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

  // ---------- финальные проверки ----------
  const allowedOps = new Set(['auth', 'subscribe', 'unsubscribe', 'ping', 'chat_media'])
  for (const s of [sim, sim8, sim9]) {
    for (const m of s.wsOps) assert.ok(allowedOps.has(m.op), `Недопустимая WS-операция: ${m.op}`)
    assert.deepStrictEqual(s.unexpected, [], `Неожиданные запросы: ${JSON.stringify(s.unexpected)}`)
  }
  for (const [name, p] of [['основной', main], ['старый сервер', oldPage], ['без IDB', ndbPage]]) {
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
