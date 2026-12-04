import { Loader2, RotateCw, Settings2, TriangleAlert, X } from '../lib/icons'
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { api, ApiError } from '../api'
import { addonUrl, openAddonSettings, type ServerAddon } from '../lib/addons'
import { insertIntoComposer, setComposerDraft } from '../lib/composer-insert'
import { baseName, foldPath } from '../lib/format'
import { sessionFolder } from '../lib/sessions'
import { newSession, sendMessage, toast, useStore } from '../store'
import type { AgentEngine } from '../types'
import { AddonIcon } from './AddonIcon'
import { isMobile } from './Sheet'

/**
 * Панель аддона v2: HTML из репозитория в iframe с непрозрачным origin (без allow-same-origin)
 * и CSP без сети. Всё, что панель умеет, — методы моста ниже. Контракт: backend/ADDONS.md.
 */
const SANDBOX = 'allow-scripts allow-forms allow-popups allow-popups-to-escape-sandbox'
const THEME_KEYS = ['bg', 'side', 'surface', 'surface2', 'line', 'fg', 'muted', 'faint', 'accent', 'accent-hi', 'on-accent', 'ok', 'bad', 'warn', 'info'] as const
const iconButton = 'shrink-0 rounded-md p-2 text-muted hover:bg-surface2 hover:text-fg'

class BridgeError extends Error {
  code: string
  constructor(code: string, message: string) {
    super(message)
    this.code = code
  }
}

function readTheme() {
  const root = document.documentElement
  const style = getComputedStyle(root)
  const colors = Object.fromEntries(THEME_KEYS.map((key) => [key, style.getPropertyValue(`--color-${key}`).trim()]))
  return {
    mode: root.dataset.theme === 'light' ? 'light' : 'dark',
    colors,
    fonts: { sans: style.getPropertyValue('--font-sans').trim(), mono: style.getPropertyValue('--font-mono').trim() },
  }
}

function useTheme() {
  const [theme, setTheme] = useState(readTheme)
  useEffect(() => {
    const observer = new MutationObserver(() => setTheme((prev) => {
      const next = readTheme()
      return JSON.stringify(next) === JSON.stringify(prev) ? prev : next
    }))
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ['style', 'class', 'data-theme'] })
    return () => observer.disconnect()
  }, [])
  return theme
}

/** Что панель знает об Omnex: открытый чат и недавние проекты. Без истории сообщений. */
function useAddonContext() {
  const chatId = useStore((s) => (s.page === 'chat' ? s.current : null))
  const view = useStore((s) => (chatId ? s.views[chatId] : undefined))
  const sessions = useStore((s) => s.sessions)
  const title = sessions.find((x) => x.id === chatId)?.title || ''
  const cwd = view ? sessionFolder(view) : sessionFolder(sessions.find((x) => x.id === chatId)) || null
  const running = !!view?.state.running
  const engine = view?.engine || 'claude'
  const projects = useMemo(() => {
    const out: { cwd: string; name: string }[] = []
    for (const s of [...sessions].sort((a, b) => b.updated - a.updated)) {
      const folder = sessionFolder(s)
      if (folder && !out.some((p) => foldPath(p.cwd) === foldPath(folder))) out.push({ cwd: folder, name: baseName(folder) })
      if (out.length >= 10) break
    }
    return out
  }, [sessions])
  return useMemo(() => ({
    chat: chatId ? { id: chatId, title, cwd: cwd || null, engine, running } : null,
    projects,
    mobile: isMobile(),
  }), [chatId, title, cwd, engine, running, projects])
}

const text = (value: unknown, name: string, max = 200_000) => {
  if (typeof value !== 'string' || value.length > max) throw new BridgeError('bad_request', `Параметр ${name} должен быть строкой`)
  return value
}

export function AddonPanel({ addon, onClose }: { addon: ServerAddon; onClose: () => void }) {
  const { repo, manifest, settings } = addon
  const frame = useRef<HTMLIFrameElement>(null)
  const [html, setHtml] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [reload, setReload] = useState(0)
  const theme = useTheme()
  const context = useAddonContext()
  const live = useRef({ theme, context, settings, onClose })
  useLayoutEffect(() => { live.current = { theme, context, settings, onClose } })

  useEffect(() => {
    let cancelled = false
    setHtml(null)
    setError(null)
    api<{ html: string }>(addonUrl(repo, '/panel'))
      .then((r) => { if (!cancelled) setHtml(r.html) })
      .catch((e: Error) => { if (!cancelled) setError(e.message) })
    return () => { cancelled = true }
  }, [repo, addon.commit, reload])

  const post = useCallback((message: unknown) => frame.current?.contentWindow?.postMessage(message, '*'), [])
  const emit = useCallback((event: string, data: unknown) => post({ type: 'omnex:event', event, data }), [post])

  useEffect(() => emit('theme', theme), [emit, theme])
  useEffect(() => emit('context', context), [emit, context])
  useEffect(() => emit('settings', settings), [emit, settings])
  useEffect(() => {
    const onVisibility = () => emit('visibility', { visible: document.visibilityState === 'visible' })
    document.addEventListener('visibilitychange', onVisibility)
    return () => document.removeEventListener('visibilitychange', onVisibility)
  }, [emit])

  const call = useCallback(async (method: string, params: any): Promise<unknown> => {
    const { context: ctx } = live.current
    switch (method) {
      case 'init':
        return { api: 1, addon: { repo, name: manifest.name, version: manifest.version }, theme: live.current.theme, context: ctx, settings: live.current.settings }
      case 'fetch':
        try {
          return await api(addonUrl(repo, '/fetch'), { method: 'POST', json: {
            url: text(params?.url, 'url', 8192), method: params?.method || 'GET', headers: params?.headers || {},
            body: params?.body ?? null, as: params?.as === 'base64' ? 'base64' : 'text',
          } })
        } catch (e) {
          if (e instanceof BridgeError) throw e
          const status = e instanceof ApiError ? e.status : 0
          throw new BridgeError(status === 403 ? 'forbidden_origin' : status === 428 ? 'not_configured' : 'network', (e as Error).message)
        }
      case 'storage.get':
        return api(addonUrl(repo, '/storage'))
      case 'storage.set':
        if (!params?.data || typeof params.data !== 'object' || Array.isArray(params.data)) throw new BridgeError('bad_request', 'data должен быть объектом')
        return api(addonUrl(repo, '/storage'), { method: 'PUT', json: { data: params.data } })
      case 'composer.insert': {
        if (!ctx.chat) throw new BridgeError('no_chat', 'Откройте чат, чтобы вставить текст')
        insertIntoComposer(ctx.chat.id, text(params?.text, 'text'), true)
        if (ctx.mobile) live.current.onClose()
        return {}
      }
      case 'chat.start': {
        const prompt = text(params?.prompt, 'prompt')
        const engine: AgentEngine = params?.engine === 'codex' || params?.engine === 'claude' ? params.engine : useStore.getState().engine
        const cwd = params?.cwd === undefined ? ctx.chat?.cwd ?? null : params.cwd === null ? null : text(params.cwd, 'cwd', 4096)
        await newSession(cwd, engine)
        const sid = useStore.getState().current
        if (!sid) throw new BridgeError('failed', 'Не удалось создать чат')
        if (params?.send === false) setComposerDraft(sid, prompt)
        else if (!sendMessage(sid, prompt)) setComposerDraft(sid, prompt)
        if (ctx.mobile) live.current.onClose()
        return { chatId: sid }
      }
      case 'settings.open':
        openAddonSettings(repo)
        return {}
      case 'toast':
        toast(text(params?.text, 'text', 500))
        return {}
      case 'open': {
        const url = text(params?.url, 'url', 8192)
        if (!/^https?:\/\//i.test(url)) throw new BridgeError('bad_request', 'Можно открыть только http(s)-ссылку')
        window.open(url, '_blank', 'noopener,noreferrer')
        return {}
      }
      case 'clipboard.write':
        await navigator.clipboard.writeText(text(params?.text, 'text'))
        return {}
      case 'panel.close':
        live.current.onClose()
        return {}
      default:
        throw new BridgeError('unknown_method', `Неизвестный метод ${method}`)
    }
  }, [repo, manifest.name, manifest.version])

  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      // Принимаем сообщения только от своего iframe; origin у песочницы всегда «null».
      if (!frame.current || event.source !== frame.current.contentWindow) return
      const msg = event.data
      if (!msg || msg.type !== 'omnex:request' || typeof msg.id !== 'string' || typeof msg.method !== 'string') return
      call(msg.method, msg.params).then(
        (result) => post({ type: 'omnex:response', id: msg.id, ok: true, result }),
        (e: Error) => post({ type: 'omnex:response', id: msg.id, ok: false, error: { code: e instanceof BridgeError ? e.code : 'failed', message: e.message } }),
      )
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [call, post])

  const title = manifest.panel?.title || manifest.name
  return <div className="flex min-h-0 flex-1 flex-col">
    <header className="pt-safe flex min-h-12 shrink-0 items-center gap-2 border-b border-line px-2">
      <span className="ml-1.5 flex shrink-0 text-accent"><AddonIcon addon={addon} size={17} /></span>
      <span className="min-w-0 flex-1 truncate text-sm font-medium">{title}</span>
      {!settings.configured && <button onClick={() => openAddonSettings(repo)} className="rounded-md border border-warn/50 px-2 py-1 text-xs text-warn hover:bg-surface2">Не настроен</button>}
      <button title="Перезагрузить панель" aria-label="Перезагрузить панель" onClick={() => setReload((n) => n + 1)} className={iconButton}><RotateCw size={15} /></button>
      <button title="Настройки аддона" aria-label="Настройки аддона" onClick={() => openAddonSettings(repo)} className={iconButton}><Settings2 size={16} /></button>
      <button title="Закрыть панель" aria-label="Закрыть панель" onClick={onClose} className={iconButton}><X size={19} /></button>
    </header>
    {error ? <div role="alert" className="m-4 space-y-3 rounded-xl border border-line p-4 text-sm">
      <p className="flex items-center gap-2"><TriangleAlert size={16} className="text-warn" /> {error}</p>
      <button className="rounded-lg border border-line px-3 py-1.5 hover:bg-surface2" onClick={() => setReload((n) => n + 1)}>Повторить</button>
    </div> : html === null ? <div role="status" className="flex flex-1 items-center justify-center gap-2 text-sm text-muted"><Loader2 size={16} className="animate-spin" /> Загружаем {title}…</div>
      : <iframe key={reload} ref={frame} title={title} srcDoc={html} sandbox={SANDBOX} allow="clipboard-write"
        referrerPolicy="no-referrer" className="min-h-0 w-full flex-1 border-0 bg-bg" />}
  </div>
}
