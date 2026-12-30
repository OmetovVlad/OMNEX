/** Оболочка приложения для офлайн-запуска: index.html, бандлы сборки, шрифты и иконки.
 *  /api, build.json и всё вне явного списка всегда идут в сеть — свежесть данных и проверка входа не кэшируются.
 *  Навигация: подстраховка HTML только для «/» и «/index.html»; сеть с коротким таймаутом,
 *  при медленной/недоступной сети и при ошибке сервера (5xx) — сохранённый index.html.
 *  Под ключом «/» хранится только успешный итоговый ответ 200 text/html без редиректа.
 *  Статика сборки: из кэша сразу, недостающие скачиваются при первом обращении.
 *  Список файлов сборки присылает страница (pwa.ts) сообщением CACHE_URLS активному worker'у. */
const CACHE = 'omnex-shell-v2'
const INDEX_KEY = '/'
// Файлы, которые оболочка подгружает сама при установке; остальное — по требованию.
const SHELL = ['/', '/manifest.webmanifest', '/logo.png', '/favicon.ico', '/favicon-32.png', '/apple-touch-icon.png']
// Картинки офиса кэшируются по требованию, но не предзагружаются при установке.
const OFFICE_IMAGES = ['/office/office.png', '/office/office-day.png', '/office/office-dusk.png']
// Пути, которым навигация имеет право подставить HTML-оболочку.
const ENTRIES = new Set(['/', '/index.html'])
const ASSET_EXTS = ['.js', '.mjs', '.css', '.woff', '.woff2', '.ttf', '.otf', '.eot', '.png', '.svg', '.ico', '.webp']
const NAV_TIMEOUT_MS = 1200

// Что можно класть в кэш: запрещённое напрямую, явные списки оболочки и офиса,
// либо /assets/ с известными расширениями сборки.
function cacheable(pathname) {
  if (pathname.startsWith('/api/') || pathname === '/sw.js' || pathname === '/build.json') return false
  if (SHELL.includes(pathname) || OFFICE_IMAGES.includes(pathname)) return true
  const lower = pathname.toLowerCase()
  return lower.startsWith('/assets/') && ASSET_EXTS.some((ext) => lower.endsWith(ext))
}

async function openCache() {
  try { return await caches.open(CACHE) } catch { return null } // CacheStorage недоступен — работаем без кеша
}

async function readCached(key) {
  try { const cache = await openCache(); return cache ? await cache.match(key) : null } catch { return null }
}

// Под ключом страницы хранится только успешный итоговый HTML без редиректа.
async function putIndex(cache, response) {
  if (!response || response.status !== 200 || response.redirected) return
  if (!(response.headers.get('content-type') || '').includes('text/html')) return
  try { await cache.put(INDEX_KEY, response) } catch { }
}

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
    if (!cacheable(url.pathname)) return
    const key = url.pathname + url.search
    try {
      const response = await fetch(key, { cache: 'no-cache' }) // обходим HTTP-кэш браузера: в оболочку попадает только свежий ответ
      if (url.pathname === '/') await putIndex(cache, response)
      else await putOk(cache, key, response)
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
  // Ключ страницы из CACHE_URLS исключаем: index обновляет только навигация,
  // иначе сообщение, доставшееся старому worker'у, могло затереть свежий HTML.
  const urls = (Array.isArray(event.data.urls) ? event.data.urls : [])
    .filter((u) => typeof u === 'string')
    .filter((u) => { try { return !ENTRIES.has(new URL(u, self.location.origin).pathname) } catch { return false } })
  event.waitUntil((async () => {
    const cache = await openCache()
    if (cache) await fill(cache, urls)
    const port = event.ports && event.ports[0]
    if (port) port.postMessage({ done: true })
  })())
})

async function navigation(event) {
  const cached = await readCached(INDEX_KEY)
  if (!cached) {
    const response = await fetch(event.request)
    const cache = await openCache()
    if (cache) await putIndex(cache, response.clone())
    return response
  }
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), NAV_TIMEOUT_MS)
  try {
    const response = await fetch(event.request, { signal: controller.signal })
    clearTimeout(timer)
    if (response.ok) {
      const cache = await openCache()
      if (cache) await putIndex(cache, response.clone())
      return response
    }
  } catch { clearTimeout(timer) }
  return cached // медленная/недоступная сеть или ошибка сервера — открываем сохранённую копию
}

async function staticAsset(event) {
  const key = new URL(event.request.url)
  const url = key.pathname + key.search
  const cached = await readCached(url)
  if (cached) return cached
  const response = await fetch(event.request)
  if (response.ok) {
    const cache = await openCache()
    if (cache) event.waitUntil(putOk(cache, url, response.clone()))
  }
  return response
}

self.addEventListener('fetch', (event) => {
  const request = event.request
  if (request.method !== 'GET') return
  let url
  try { url = new URL(request.url) } catch { return }
  if (url.origin !== self.location.origin) return
  if (request.mode === 'navigate') {
    // HTML-подстановка только для главной страницы; прочим навигациям
    // (тот же /logo.png в новой вкладке) ничего не подставляем.
    if (!ENTRIES.has(url.pathname)) return
    event.respondWith(navigation(event).catch(() => readCached(INDEX_KEY)))
    return
  }
  // API, build.json, пользовательские файлы и всё вне списка — как обычно, прямо в сеть.
  if (!cacheable(url.pathname)) return
  if (ENTRIES.has(url.pathname)) return // ключ страницы вне навигации не трогаем: иначе затёрся бы index
  if (request.headers.has('range')) return // диапазонные запросы шрифтов идут напрямую
  event.respondWith(staticAsset(event).catch(() => readCached(url.pathname + url.search)))
})