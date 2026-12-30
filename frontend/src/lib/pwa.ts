/** Регистрация Service Worker и докэширование текущих файлов сборки.
 *  SW ставит оболочку из index.html ещё до первого показа, а здесь ему передаются
 *  hashed-бандлы, стили, шрифты и иконки этой страницы, чтобы второе открытие было
 *  мгновенным даже без сети. В dev-режиме SW не регистрируется. */
const SHELL_FILES = new Set(['/', '/logo.png', '/favicon.ico', '/favicon-32.png', '/apple-touch-icon.png', '/manifest.webmanifest'])

function assetUrls(): string[] {
  const urls = new Set<string>()
  const add = (raw: string | null | undefined) => {
    if (!raw) return
    try {
      const url = new URL(raw, location.href)
      if (url.origin !== location.origin) return
      // Только оболочка сборки: картинки переписок и /api сюда не попадают.
      if (!url.pathname.startsWith('/assets/') && !SHELL_FILES.has(url.pathname)) return
      urls.add(url.pathname + url.search)
    } catch { /* пропускаем некорректный адрес */ }
  }
  document.querySelectorAll<HTMLElement>(
    'script[src], link[rel="stylesheet"][href], link[rel="manifest"][href], link[rel="icon"][href], link[rel="apple-touch-icon"][href], link[rel="preload"][href], img[src]',
  ).forEach((element) => {
    add((element as HTMLScriptElement).src || (element as HTMLLinkElement).href || (element as HTMLImageElement).src)
  })
  for (const entry of performance.getEntriesByType('resource')) add(entry.name)
  return [...urls]
}

export function registerServiceWorker(): void {
  if (!import.meta.env.PROD || !('serviceWorker' in navigator)) return
  const register = () => {
    navigator.serviceWorker.register('/sw.js').then(async (registration) => {
      await navigator.serviceWorker.ready
      const worker = registration.active || registration.waiting || registration.installing
      if (!worker) return
      worker.postMessage({ type: 'CACHE_URLS', urls: assetUrls() })
    }).catch(() => { /* без SW интерфейс работает как раньше, просто дольше при плохой сети */ })
  }
  if (document.readyState === 'complete') register()
  else window.addEventListener('load', register, { once: true })
}
