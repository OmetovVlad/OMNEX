/** Оболочка приложения для офлайн-запуска: HTML, JS, CSS, шрифты и иконки.
 *  /api и build.json всегда идут в сеть — свежесть данных и проверка входа не кэшируются.
 *  Навигация: сеть с коротким таймаутом, при медленной/недоступной сети — сохранённый index.html.
 *  Остальные статические файлы: из кэша сразу, недостающие скачиваются при первом обращении. */
const CACHE = 'omnex-shell-v1'
const SHELL = ['/', '/manifest.webmanifest', '/logo.png', '/favicon.ico', '/favicon-32.png', '/apple-touch-icon.png']
const NAV_TIMEOUT_MS = 1200

async function putOk(cache, url, response) {
  if (response && response.ok) {
    try { await cache.put(url, response) } catch { /* квота или неподдерживаемый ответ */ }
  }
}

async function fill(cache, urls) {
  await Promise.all([...new Set(urls)].map(async (raw) => {
    let url
    try { url = new URL(raw, self.location.origin) } catch { return }
    if (url.origin !== self.location.origin) return
    if (url.pathname.startsWith('/api/') || url.pathname === '/sw.js' || url.pathname === '/build.json') return
    try {
      const response = await fetch(url.pathname + url.search, { cache: 'no-cache' })
      await putOk(cache, url.pathname + url.search, response)
    } catch { /* сеть недоступна — попробуем в следующий раз */ }
  }))
}

self.addEventListener('install', (event) => {
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE)
    await fill(cache, SHELL)
    await self.skipWaiting()
  })())
})

self.addEventListener('activate', (event) => {
  event.waitUntil((async () => {
    const keys = await caches.keys()
    await Promise.all(keys
      .filter((key) => key.startsWith('omnex-shell-') && key !== CACHE)
      .map((key) => caches.delete(key)))
    await self.clients.claim()
  })())
})

self.addEventListener('message', (event) => {
  if (!event.data || event.data.type !== 'CACHE_URLS') return
  const urls = Array.isArray(event.data.urls) ? event.data.urls.filter((u) => typeof u === 'string') : []
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE)
    await fill(cache, urls)
    const port = event.ports && event.ports[0]
    if (port) port.postMessage({ done: true })
  })())
})

async function navigation(event) {
  const cache = await caches.open(CACHE)
  const cached = await cache.match('/')
  if (!cached) {
    const response = await fetch(event.request)
    await putOk(cache, '/', response.clone())
    return response
  }
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), NAV_TIMEOUT_MS)
  try {
    const response = await fetch(event.request, { signal: controller.signal })
    clearTimeout(timer)
    if (response.ok) {
      await putOk(cache, '/', response.clone())
      return response
    }
  } catch { clearTimeout(timer) }
  return cached
}

async function staticAsset(event) {
  const cache = await caches.open(CACHE)
  const key = new URL(event.request.url)
  const url = key.pathname + key.search
  const cached = await cache.match(url)
  if (cached) return cached
  const response = await fetch(event.request)
  if (response.ok) event.waitUntil(putOk(cache, url, response.clone()))
  return response
}

self.addEventListener('fetch', (event) => {
  const request = event.request
  if (request.method !== 'GET') return
  let url
  try { url = new URL(request.url) } catch { return }
  if (url.origin !== self.location.origin) return
  if (url.pathname.startsWith('/api/') || url.pathname === '/sw.js' || url.pathname === '/build.json') return
  if (request.mode === 'navigate' || (request.headers.get('accept') || '').includes('text/html')) {
    event.respondWith(navigation(event).catch(() => caches.match('/')))
    return
  }
  if (request.headers.has('range')) return // диапазонные запросы шрифтов идут напрямую
  event.respondWith(staticAsset(event).catch(() => caches.match(url.pathname + url.search)))
})
