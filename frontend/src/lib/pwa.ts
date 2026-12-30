/** Регистрация Service Worker и докэширование текущих файлов сборки.
 *  SW ставит оболочку из index.html ещё до первого показа, а здесь ему передаются
 *  hashed-бандлы, стили, шрифты и иконки этой страницы, чтобы второе открытие было
 *  мгновенным даже без сети. В dev-режиме SW не регистрируется. */
// Те же файлы, что и в явном списке sw.js: оболочка плюс картинки офиса из public.
const SHELL_FILES = new Set(['/', '/logo.png', '/favicon.ico', '/favicon-32.png', '/apple-touch-icon.png', '/manifest.webmanifest',
  '/office/office.png', '/office/office-day.png', '/office/office-dusk.png'])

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
  // Единственный источник hashed-бандлов для SW: страница сама отправляет их активному
  // worker'у. Каждому worker'у — ровно раз: после смены контроллера (переход со старой
  // оболочки) новый worker докэшируется заново, иначе список мог бы уйти старому.
  const pushed = new WeakSet<ServiceWorker>()
  const pushShellFiles = async () => {
    try {
      const registration = await navigator.serviceWorker.getRegistration('/sw.js')
      const worker = registration?.active ?? registration?.waiting ?? registration?.installing
      if (!worker || pushed.has(worker)) return
      pushed.add(worker)
      worker.postMessage({ type: 'CACHE_URLS', urls: assetUrls() })
    } catch { /* без SW интерфейс работает как раньше, просто дольше при плохой сети */ }
  }
  const register = () => {
    navigator.serviceWorker.register('/sw.js').then(async () => {
      navigator.serviceWorker.addEventListener('controllerchange', () => { pushShellFiles() })
      await navigator.serviceWorker.ready
      await pushShellFiles()
    }).catch(() => { /* без SW интерфейс работает как раньше, просто дольше при плохой сети */ })
  }
  if (document.readyState === 'complete') register()
  else window.addEventListener('load', register, { once: true })
}
