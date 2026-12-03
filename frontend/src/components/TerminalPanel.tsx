import { FitAddon } from '@xterm/addon-fit'
import { Terminal } from '@xterm/xterm'
import '@xterm/xterm/css/xterm.css'
import { Terminal as TerminalIcon, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { api } from '../api'
import { usePcName } from '../lib/pc'
import { inTelegram } from '../lib/telegram'
import { useChatFolder } from '../store'

const maxInput = 4096
const button = 'rounded-md border border-line px-2.5 py-1.5 text-xs hover:bg-surface2'
const iconButton = 'shrink-0 rounded-md p-2 text-muted hover:bg-surface2 hover:text-fg'
type State = { phase: 'idle' | 'connecting' | 'online' | 'closed'; text: string }

export default function TerminalPanel({ onClose }: { onClose: () => void }) {
  const pc = usePcName()
  const folder = useChatFolder()
  const host = useRef<HTMLDivElement>(null)
  const emulator = useRef<{ term: Terminal; fit: FitAddon } | null>(null)
  const socket = useRef<WebSocket | null>(null)
  const unlockRequest = useRef<AbortController | null>(null)
  const [state, setState] = useState<State>({ phase: 'idle', text: '' })
  const [notice, setNotice] = useState('')
  const [shell, setShell] = useState('')

  const sendInput = (data: string) => {
    const ws = socket.current
    if (ws?.readyState !== WebSocket.OPEN) return
    if (data.length > 65536 || ws.bufferedAmount > 262144) {
      setNotice('Слишком много ввода. Попробуйте вставить текст меньшими частями.')
      return
    }
    setNotice('')
    const chars = Array.from(data)
    for (let offset = 0; offset < chars.length; offset += maxInput)
      ws.send(JSON.stringify({ type: 'input', data: chars.slice(offset, offset + maxInput).join('') }))
  }

  useEffect(() => {
    if (!host.current) return
    const target = host.current
    const term = new Terminal({
      fontFamily: '"JetBrains Mono Variable", Consolas, Menlo, "DejaVu Sans Mono", monospace',
      fontSize: 13,
      cursorBlink: true,
      disableStdin: true,
      scrollback: 3000,
      theme: { background: '#101216', foreground: '#e6e9ef', cursor: '#e6e9ef' },
    })
    const fit = new FitAddon()
    term.loadAddon(fit)
    term.open(target)
    term.textarea?.setAttribute('aria-label', 'Ввод терминала')
    emulator.current = { term, fit }
    const data = term.onData(sendInput)
    const size = term.onResize(({ cols, rows }) => {
      const ws = socket.current
      if (ws?.readyState === WebSocket.OPEN)
        ws.send(JSON.stringify({ type: 'resize', cols: Math.min(cols, 500), rows: Math.min(rows, 250) }))
    })
    const observer = new ResizeObserver(() => fit.fit())
    observer.observe(target)
    const onPageHide = () => {
      unlockRequest.current?.abort()
      socket.current?.close(1000)
    }
    window.addEventListener('pagehide', onPageHide)
    return () => {
      window.removeEventListener('pagehide', onPageHide)
      observer.disconnect()
      data.dispose()
      size.dispose()
      unlockRequest.current?.abort()
      const ws = socket.current
      socket.current = null
      ws?.close(1000)
      emulator.current = null
      term.dispose()
    }
  }, [])

  const start = async (cwd?: string) => {
    if (!emulator.current || socket.current || unlockRequest.current) return
    setState({ phase: 'connecting', text: 'Подключение…' })
    setNotice('')
    const connection = `${location.protocol === 'https:' ? 'wss:' : 'ws:'}//${location.host}/api/terminal`
    let ws: WebSocket
    if (inTelegram) {
      const request = new AbortController()
      unlockRequest.current = request
      try {
        const { ticket } = await api<{ ticket: string }>('/api/terminal/unlock', {
          method: 'POST', signal: request.signal,
        })
        if (request.signal.aborted || !emulator.current) return
        ws = new WebSocket(`${connection}/telegram/ws`, ['omnex-terminal-v1', ticket])
      } catch (error) {
        if (!request.signal.aborted)
          setState({ phase: 'idle', text: error instanceof Error ? error.message : 'Не удалось открыть терминал' })
        return
      } finally {
        if (unlockRequest.current === request) unlockRequest.current = null
      }
    } else {
      ws = new WebSocket(`${connection}/ws`)
    }
    const { term, fit } = emulator.current
    term.reset()
    fit.fit()
    socket.current = ws
    let end = ''
    ws.onopen = () => {
      if (socket.current !== ws) return
      ws.send(JSON.stringify({ type: 'start', cwd, cols: Math.min(term.cols, 500), rows: Math.min(term.rows, 250) }))
    }
    ws.onmessage = ({ data }) => {
      if (socket.current !== ws) return
      const message = JSON.parse(data)
      if (message.type === 'ready') {
        term.options.disableStdin = false
        setShell(typeof message.shell === 'string' ? message.shell : '')
        setState({ phase: 'online', text: message.cwd })
        term.focus()
      } else if (message.type === 'output') {
        term.write(message.data, () => {
          if (ws.readyState === WebSocket.OPEN) ws.send('{"type":"ack"}')
        })
      } else if (message.type === 'error') {
        end = message.text
      } else if (message.type === 'exit') {
        end = 'Оболочка завершилась'
      }
    }
    ws.onclose = ({ code }) => {
      if (socket.current !== ws) return
      socket.current = null
      term.options.disableStdin = true
      setState({ phase: 'closed', text: end || (code === 1000 ? 'Терминал отключён' : 'Связь потеряна или доступ запрещён') })
    }
  }

  const shortcut = (key: string) => {
    sendInput(key)
    emulator.current?.term.focus()
  }

  return <section className="flex min-h-0 flex-1 flex-col">
    <header className="pt-safe flex min-h-12 shrink-0 items-center gap-2 border-b border-line px-2">
      <TerminalIcon size={17} className="ml-1 shrink-0 text-accent" />
      <div className="min-w-0 flex-1">
        <div className="truncate text-sm font-medium">{shell || 'Терминал'} · {pc}</div>
        {state.text && <div role="status" title={state.text} className="truncate text-xs text-muted">{state.text}</div>}
      </div>
      {state.phase === 'online' && <>
        <button type="button" className={button} onClick={() => shortcut('\t')}>Tab</button>
        <button type="button" aria-label="Прервать команду (Ctrl+C)" className={button} onClick={() => shortcut('\x03')}>Ctrl+C</button>
      </>}
      <button type="button" aria-label="Закрыть терминал" className={iconButton} onClick={onClose}><X size={17} /></button>
    </header>
    <div className="relative min-h-0 flex-1 bg-[#101216] p-2">
      <div ref={host} className="h-full w-full overflow-hidden" />
      {state.phase === 'idle' && <div className="absolute inset-0 grid place-items-center overflow-y-auto bg-bg p-4">
        <div className="max-w-sm text-center">
          <p className="mb-4 text-sm text-muted">Команды выполняются на компьютере-сервере с правами учётной записи WebApp.</p>
          <button type="button" className={button} onClick={() => void start()}>Открыть терминал</button>
          {folder && <button type="button" className={`${button} ml-2`} onClick={() => void start(folder)}>В папке чата</button>}
        </div>
      </div>}
    </div>
    {state.phase === 'closed' && <footer className="pb-safe flex flex-wrap gap-2 border-t border-line p-2">
      <button type="button" className={button} onClick={() => void start()}>Открыть снова</button>
      {folder && <button type="button" className={button} onClick={() => void start(folder)}>В папке чата</button>}
    </footer>}
    {notice && <div role="status" className="shrink-0 px-3 py-2 text-xs text-warn">{notice}</div>}
  </section>
}
