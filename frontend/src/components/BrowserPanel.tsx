import { AppWindow, ArrowDown, ArrowLeft, ArrowRight, ArrowUp, Globe, Hand, Monitor, Plus, Power, RefreshCw, Send, Smartphone, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { api, getToken } from '../api'
import { takeBrowserRequest, toast, useStore } from '../store'
import type { SessionInfo } from '../types'

type WindowInfo = { id: string; url: string; agent: boolean; manual: boolean; waiting: number; viewers: number }
type BrowserState = {
  local_login?: boolean
  lane?: string
  running: boolean; manual: boolean; control: boolean; url: string
  manual_expires_at?: number | null
  tabs: { id: string; url: string; active: boolean }[]
  dialog: { type: string; message: string } | null
  width: number; height: number
  waiting?: { sid: string; position: number; reason: string }[]
  windows?: { open: number; max: number; lanes: WindowInfo[] }
}
const EMPTY: BrowserState = { running: false, manual: false, control: false, url: '', tabs: [], dialog: null, width: 1280, height: 800 }
const iconButton = 'shrink-0 rounded-md p-2 text-muted hover:bg-surface2 disabled:opacity-30'

/** Подпись окна браузера: у каждого чата и запуска задания своё окно. */
function windowLabel(id: string, sessions: SessionInfo[], url = '') {
  if (id === 'main') return 'Без чата'
  const session = sessions.find((s) => s.id === id)
  if (session?.job) return `Задание: ${session.job.name}`
  if (session) return session.title || 'Чат'
  try { if (url && url !== 'about:blank') return new URL(url).hostname } catch { /* not a URL */ }
  return `Окно ${id.slice(0, 8)}`
}

export function BrowserPanel({ onClose }: { onClose: () => void }) {
  // По умолчанию панель показывает окно открытого чата; без чата — последнее активное окно.
  const current = useStore((s) => (s.page === 'chat' ? s.current : null))
  const sessions = useStore((s) => s.sessions)
  const [picked, setPicked] = useState<string | null>(null)
  const target = picked ?? current
  const lastError = useRef('')
  const [state, setState] = useState<BrowserState>(EMPTY)
  const [connected, setConnected] = useState(false)
  const [frame, setFrame] = useState(false)
  const [address, setAddress] = useState('')
  const [text, setText] = useState('')
  const [message, setMessage] = useState('Подключение к браузеру…')
  const [retry, setRetry] = useState(0)
  const [now, setNow] = useState(() => Date.now())
  const canvas = useRef<HTMLCanvasElement>(null)
  const addressInput = useRef<HTMLInputElement>(null)
  const socket = useRef<WebSocket | null>(null)
  const touch = useRef<{ x: number; y: number } | null>(null)
  const stateKey = useRef('')
  const lastActivity = useRef(0)
  // Адрес, который попросили открыть другие панели (например, локальный сервер из «Служб»).
  const openRequest = useStore((s) => s.browserRequest)
  const pendingOpen = useRef<{ url: string; id: number } | null>(null)
  const live = useRef({ connected: false, control: false })
  const openPending = () => {
    const want = pendingOpen.current
    const ws = socket.current
    if (!want || !live.current.connected || ws?.readyState !== WebSocket.OPEN) return
    pendingOpen.current = null
    takeBrowserRequest(want.id)
    // Команды выполняются по порядку: сначала управление окном, затем новая вкладка
    if (!live.current.control) ws.send(JSON.stringify({ op: 'control', take: true }))
    ws.send(JSON.stringify({ op: 'action', command: { action: 'new_tab', url: want.url } }))
  }
  useEffect(() => {
    if (!openRequest) return
    pendingOpen.current = openRequest
    openPending()
  }, [openRequest])

  useEffect(() => {
    if (!state.control) return
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [state.control])

  // Другой чат открыт — панель снова следует за ним.
  useEffect(() => setPicked(null), [current])

  useEffect(() => {
    let disposed = false, timer: number | undefined, ping: number | undefined, sequence = 0
    let shown: string | null = target // after a reconnect keep showing the same window
    const connect = () => {
      if (disposed) return
      const ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/api/browser/ws`)
      socket.current = ws
      ws.onopen = () => {
        ws.send(JSON.stringify({ op: 'auth', token: getToken(), lane: shown }))
        ping = window.setInterval(() => ws.readyState === WebSocket.OPEN && ws.send(JSON.stringify({ op: 'ping' })), 20000)
      }
      ws.onmessage = e => {
        if (disposed || socket.current !== ws) return
        const m = JSON.parse(e.data)
        if (m.type === 'error') { lastError.current = m.text; setMessage(m.text); toast(m.text); return }
        if (m.type !== 'frame' && m.type !== 'state') return
        setConnected(true)
        live.current = { connected: true, control: !!m.control }
        openPending()
        shown = m.lane || shown
        const next: BrowserState = { running: m.running, local_login: m.local_login, lane: m.lane, manual: m.manual, control: m.control, manual_expires_at: m.manual_expires_at, url: m.url, tabs: m.tabs, dialog: m.dialog, width: m.width, height: m.height, waiting: m.waiting, windows: m.windows }
        const key = JSON.stringify(next)
        if (key !== stateKey.current) { stateKey.current = key; setState(next) }
        if (document.activeElement !== addressInput.current) setAddress(m.url === 'about:blank' ? '' : m.url)
        setMessage('')
        if (m.type === 'frame') {
          const seq = ++sequence, image = new Image()
          image.onload = () => {
            if (disposed || seq !== sequence) return
            const ctx = canvas.current?.getContext('2d')
            ctx?.drawImage(image, 0, 0, m.width, m.height)
            setFrame(true)
          }
          image.src = `data:image/jpeg;base64,${m.data}`
        }
      }
      ws.onclose = e => {
        clearInterval(ping)
        if (disposed || socket.current !== ws) return
        setConnected(false)
        live.current = { connected: false, control: false }
        setState(s => ({ ...s, control: false }))
        if (e.code === 4409) return setMessage(lastError.current || 'Все окна браузера заняты') // не переподключаться впустую
        setMessage(e.code === 4401 ? 'Сессия входа истекла. Обновите страницу.' : 'Соединение прервано. Переподключение…')
        if (e.code !== 4401 && e.code !== 4403) timer = window.setTimeout(connect, 2000)
      }
      ws.onerror = () => ws.close()
    }
    stateKey.current = ''
    live.current = { connected: false, control: false }
    setFrame(false)
    setConnected(false)
    setMessage('Подключение к браузеру…')
    connect()
    return () => { disposed = true; clearTimeout(timer); clearInterval(ping); socket.current?.close(); socket.current = null }
  }, [retry, target])

  const send = (payload: object) => {
    if (socket.current?.readyState !== WebSocket.OPEN) return toast('Нет соединения с браузером')
    socket.current.send(JSON.stringify(payload))
  }
  const action = (command: object) => send({ op: 'action', command })
  const activity = () => {
    if (!state.control || Date.now() - lastActivity.current < 5000) return
    lastActivity.current = Date.now()
    send({ op: 'activity' })
  }
  const idleLeft = Math.max(0, Math.ceil(((state.manual_expires_at || 0) * 1000 - now) / 1000))
  const point = (x: number, y: number) => {
    const rect = canvas.current!.getBoundingClientRect()
    return { x: Math.max(0, Math.min(state.width, (x - rect.left) / rect.width * state.width)), y: Math.max(0, Math.min(state.height, (y - rect.top) / rect.height * state.height)) }
  }
  const click = (x: number, y: number) => { if (state.control) action({ action: 'click', ...point(x, y) }) }
  const stopBrowser = async () => {
    try { await api('/api/browser/stop', { method: 'POST' }); setFrame(false) } catch (e: any) { toast(e.message) }
  }
  const shownLane = target ?? state.lane ?? ''
  const windowInfo = new Map((state.windows?.lanes || []).map((w) => [w.id, w]))
  const windowIds = [...new Set([...(current ? [current] : []), ...(shownLane ? [shownLane] : []), ...windowInfo.keys()])]
  const windowOption = (id: string) => {
    const info = windowInfo.get(id)
    const notes = [id === current && 'этот чат', info?.manual && 'вручную', info?.agent && 'агент работает', !info && 'окно откроется'].filter(Boolean)
    return `${windowLabel(id, sessions, info?.url)}${notes.length ? ` · ${notes.join(' · ')}` : ''}`
  }

  return (
    <section aria-label="Трансляция браузера" onPointerDownCapture={activity} onKeyDownCapture={activity} onInputCapture={activity} className="flex h-full min-h-0 min-w-0 flex-col">
      <header className="pt-safe flex min-h-12 shrink-0 items-center gap-2 border-b border-line px-2">
        <Globe size={17} className="shrink-0 text-accent" />
        <span className="flex-1 text-sm font-medium">Браузер</span>
        <span className={`text-xs ${connected && state.running ? 'text-ok' : 'text-faint'}`}>{connected ? state.running ? 'В эфире' : 'Остановлен' : 'Подключение'}</span>
        <button title="Остановить браузер (все окна)" onClick={stopBrowser} className={iconButton}><Power size={16} /></button>
        <button title="Закрыть панель" onClick={onClose} className={iconButton}><X size={19} /></button>
      </header>
      <div className="flex shrink-0 items-center gap-2 border-b border-line px-2 py-1 text-xs">
        <AppWindow size={14} className="shrink-0 text-muted" />
        <select aria-label="Окно браузера" value={shownLane} onChange={(e) => setPicked(e.target.value)}
          className="min-w-0 flex-1 truncate rounded-md border border-line bg-surface px-2 py-1.5 outline-none">
          {!shownLane && <option value="">Окно браузера</option>}
          {windowIds.map((id) => <option key={id} value={id}>{windowOption(id)}</option>)}
        </select>
        {state.windows && <span title="Открыто окон / максимум" className="shrink-0 text-faint">{state.windows.open}/{state.windows.max}</span>}
      </div>
      {state.local_login && <div className="m-2 rounded-lg border border-line bg-surface p-3 text-sm">На ПК открывается обычный Edge с профилем WebApp. Войдите в нём на сайт, закройте все его окна и нажмите «Запустить браузер». Во время входа трансляция приостановлена.</div>}
      <div className="flex shrink-0 items-center gap-1 border-b border-line px-1 py-1">
        <button title="Назад" disabled={!state.control} onClick={() => action({ action: 'back' })} className={iconButton}><ArrowLeft size={15} /></button>
        <button title="Вперёд" disabled={!state.control} onClick={() => action({ action: 'forward' })} className={`${iconButton} hidden sm:block`}><ArrowRight size={15} /></button>
        <button title="Обновить страницу" disabled={!state.control} onClick={() => action({ action: 'reload' })} className={iconButton}><RefreshCw size={14} /></button>
        <form className="flex min-w-0 flex-1" onSubmit={e => { e.preventDefault(); action({ action: 'navigate', url: address }); addressInput.current?.blur() }}>
          <input ref={addressInput} aria-label="Адрес сайта" placeholder="https://…" value={address} onChange={e => setAddress(e.target.value)} readOnly={!state.control} className="min-w-0 flex-1 rounded-l-md border border-line bg-surface px-2 py-1.5 text-xs outline-none" />
          <button title="Открыть адрес" disabled={!state.control || !address.trim()} className="rounded-r-md border border-l-0 border-line px-2 disabled:opacity-30"><ArrowRight size={14} /></button>
        </form>
      </div>
      <div className="flex shrink-0 gap-1 overflow-x-auto border-b border-line px-2 py-1">
        {state.tabs.map((tab, i) => <div key={tab.id} className={`flex max-w-48 shrink-0 items-center rounded-md text-xs ${tab.active ? 'bg-surface2 text-fg' : 'text-muted'}`}>
          <button disabled={!state.control} onClick={() => action({ action: 'select_tab', tab: tab.id })} className="truncate px-2 py-1.5">{tab.url === 'about:blank' ? 'Новая вкладка' : (() => { try { return new URL(tab.url).hostname } catch { return `Вкладка ${i + 1}` } })()}</button>
          <button title="Закрыть вкладку" disabled={!state.control} onClick={() => action({ action: 'close_tab', tab: tab.id })} className="p-1"><X size={12} /></button>
        </div>)}
        <button title="Новая вкладка" disabled={!state.control} onClick={() => action({ action: 'new_tab' })} className={iconButton}><Plus size={14} /></button>
      </div>
      <div className="flex shrink-0 flex-wrap items-center gap-2 px-3 py-2 text-xs">
        <button disabled={!connected || (state.manual && !state.control)} onClick={() => send({ op: 'control', take: !state.control })} className={`flex items-center gap-1.5 rounded-lg border px-3 py-2 disabled:opacity-40 ${state.control ? 'border-accent bg-accent/15 text-accent' : 'border-line bg-surface text-fg'}`}><Hand size={14} />{state.control ? 'Вернуть агенту' : 'Взять управление'}</button>
        <span className="text-muted">{state.control ? 'Вы управляете · агент ждёт' : state.manual ? 'Окном управляют в другой вкладке' : 'Просмотр · агент может работать'}</span>
        {state.control && state.manual_expires_at && <span className="text-faint">Без действий вернётся агенту через {Math.floor(idleLeft / 60)}:{String(idleLeft % 60).padStart(2, '0')}</span>}
        {!!state.waiting?.length && <span className="text-accent">Очередь окна: {state.waiting.length}</span>}
        <button title={state.width === 430 ? 'Вид для компьютера' : 'Мобильный вид'} disabled={!state.control} onClick={() => action({ action: 'viewport', width: state.width === 430 ? 1280 : 430 })} className={`${iconButton} ml-auto`}>{state.width === 430 ? <Monitor size={16} /> : <Smartphone size={16} />}</button>
      </div>
      {message && <div role="status" className="mx-3 mb-2 rounded-md bg-surface2 px-3 py-2 text-xs text-muted">{message}<button onClick={() => { setFrame(false); setRetry(v => v + 1) }} className="ml-2 underline">Повторить</button></div>}
      {!state.running && connected && <button onClick={() => { setFrame(false); setRetry(v => v + 1) }} className="mx-3 mb-2 rounded-lg bg-accent px-3 py-2 text-sm text-on-accent">Запустить браузер</button>}
      {state.dialog && <div className="mx-3 mb-2 rounded-lg border border-line bg-surface p-3 text-sm"><p className="break-words">{state.dialog.message}</p>{state.control && <div className="mt-2 flex gap-3"><button onClick={() => action({ action: 'dialog', accept: false })}>Отмена</button><button onClick={() => action({ action: 'dialog', accept: true, text })}>Подтвердить</button></div>}</div>}
      <div className={`flex min-h-0 flex-1 items-start justify-center overflow-auto bg-black/5 p-1 ${state.control ? '' : 'pb-safe'}`}>
        {!frame && <div className="p-8 text-center text-sm text-muted">Ожидание изображения браузера…</div>}
        <canvas ref={canvas} width={state.width} height={state.height} aria-label="Страница браузера" tabIndex={state.control ? 0 : -1}
          className={`block h-auto max-h-full w-auto max-w-full shrink-0 outline-none ${frame ? '' : 'hidden'} ${state.control ? 'touch-none cursor-crosshair' : ''}`}
          onClick={e => { if (e.detail > 0) { canvas.current?.focus({ preventScroll: true }); click(e.clientX, e.clientY) } }}
          onTouchStart={e => { if (state.control) touch.current = { x: e.touches[0].clientX, y: e.touches[0].clientY } }}
          onTouchEnd={e => {
            if (!state.control || !touch.current) return
            e.preventDefault()
            const start = touch.current, end = e.changedTouches[0]; touch.current = null
            if (Math.abs(end.clientY - start.y) > 12 || Math.abs(end.clientX - start.x) > 12) action({ action: 'scroll', dy: (start.y - end.clientY) * 3, dx: (start.x - end.clientX) * 3 })
            else click(end.clientX, end.clientY)
          }}
          onWheel={e => { if (state.control) action({ action: 'scroll', dx: e.deltaX, dy: e.deltaY }) }}
          onKeyDown={e => {
            if (!state.control || ['Control', 'Shift', 'Alt', 'Meta'].includes(e.key)) return
            e.preventDefault()
            if (e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) action({ action: 'text', text: e.key })
            else action({ action: 'key', key: `${e.ctrlKey ? 'Control+' : ''}${e.metaKey ? 'Meta+' : ''}${e.altKey ? 'Alt+' : ''}${e.shiftKey && e.key.length > 1 ? 'Shift+' : ''}${e.key === ' ' ? 'Space' : e.key}` })
          }} />
      </div>
      {state.control && <div className="pb-safe shrink-0 space-y-2 border-t border-line bg-surface p-2">
        <form className="flex gap-2" onSubmit={e => { e.preventDefault(); if (text) { action({ action: 'text', text }); setText('') } }}>
          <input aria-label="Текст для ввода на странице" type="password" autoComplete="off" value={text} onChange={e => setText(e.target.value)} placeholder="Текст или пароль для ввода…" className="min-w-0 flex-1 rounded-md border border-line bg-bg px-2 py-2 text-sm outline-none" />
          <button title="Ввести текст" disabled={!text} className="rounded-md bg-accent px-3 text-on-accent disabled:opacity-30"><Send size={16} /></button>
        </form>
        <div className="flex flex-wrap gap-1">
          {['Tab', 'Enter', 'Backspace', 'Escape', 'Control+a'].map(key => <button key={key} onClick={() => action({ action: 'key', key })} className="rounded-md border border-line px-2 py-1.5 text-xs text-muted">{key === 'Control+a' ? 'Выделить всё' : key}</button>)}
          <button title="Прокрутить вверх" onClick={() => action({ action: 'scroll', dy: -500 })} className={iconButton}><ArrowUp size={14} /></button>
          <button title="Прокрутить вниз" onClick={() => action({ action: 'scroll', dy: 500 })} className={iconButton}><ArrowDown size={14} /></button>
        </div>
      </div>}
    </section>
  )
}
