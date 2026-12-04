import { ChevronRight, Container, ExternalLink, Globe, Loader2, Lock, Network, RefreshCw, Server, Square, X } from '../lib/icons'
import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../api'
import { baseName, timeAgo } from '../lib/format'
import { openInBrowser, toast, useChatFolder, useStore } from '../store'
import { writeSynced } from '../lib/synced'

type Port = { port: number; hosts: string[]; network: boolean; http?: { scheme: string; status: number; title: string | null } | null }
type Process = {
  kind: 'process'; pid: number; name: string; exe: string; cwd: string; cmdline: string; started: number; project: string
  ports: Port[]; launcher: { kind: 'webapp' | 'agent' | 'user'; agent: string | null }; system: boolean; role: string | null
}
type DockerContainer = { kind: 'container'; id: string; name: string; image: string; status: string; service: string | null; compose: string | null; project: string; ports: Port[] }
type Services = { scope: 'project' | 'all'; roots: string[]; processes: Process[]; containers: DockerContainer[]; docker: 'on' | 'off' | 'missing' }
type Item = Process | DockerContainer

const SCOPE_KEY = 'services:scope'
const iconButton = 'shrink-0 rounded-md p-2 text-muted hover:bg-surface2 hover:text-fg'
const spinner = (size = 14) => <Loader2 size={size} className="shrink-0 animate-spin" />
// Страница открыта на самом ПК — тогда localhost доступен и в обычном браузере.
const onThisPc = ['localhost', '127.0.0.1', '[::1]'].includes(location.hostname)
const portUrl = (port: Port) => `${port.http?.scheme ?? 'http'}://localhost:${port.port}/`

function launcherText(item: Process) {
  const { kind, agent } = item.launcher
  // Если родительский процесс уже завершился, кто запускал — не узнать; это тоже «вне WebApp».
  return kind === 'webapp' ? `запустил ${agent ?? 'агент'} в WebApp` : kind === 'agent' ? `запустил ${agent} в терминале` : 'запущен вне WebApp'
}

function title(item: Item) {
  const http = item.ports.find((p) => p.http?.title)?.http?.title
  if (item.kind === 'container') return item.service || item.name
  return http || item.name.replace(/\.exe$/i, '')
}

export function ServicesPanel({ onClose }: { onClose: () => void }) {
  const chatFolder = useChatFolder()
  const [scopeChoice, setScopeChoice] = useState<'project' | 'all'>(() => (localStorage.getItem(SCOPE_KEY) === 'all' ? 'all' : 'project'))
  const scope = chatFolder && scopeChoice === 'project' ? 'project' : 'all'
  const key = scope === 'project' ? chatFolder! : '*'
  const [data, setData] = useState<{ key: string; value: Services } | null>(null)
  const [failure, setFailure] = useState<{ key: string; text: string } | null>(null)
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState<string | null>(null)
  const [showSystem, setShowSystem] = useState(false)
  const request = useRef(0)
  const shown = data?.key === key ? data.value : null
  const error = failure?.key === key ? failure.text : ''
  const running = useStore((s) => s.running.size)

  const load = useCallback(async (quiet = false) => {
    const id = ++request.current
    if (!quiet) setLoading(true)
    try {
      const value = await api<Services>(`/api/services${key === '*' ? '' : `?path=${encodeURIComponent(key)}`}`)
      if (id !== request.current) return
      setData({ key, value })
      setFailure(null)
    } catch (e: any) {
      if (id === request.current && !quiet) setFailure({ key, text: e.message })
    } finally {
      if (id === request.current) setLoading(false)
    }
  }, [key])

  useEffect(() => { void load() }, [load])
  // Серверы появляются и исчезают сами (их запускают агенты) — пока панель открыта, список обновляется.
  useEffect(() => {
    const tick = () => { if (document.visibilityState === 'visible') void load(true) }
    const timer = window.setInterval(tick, 4000)
    window.addEventListener('focus', tick)
    return () => { clearInterval(timer); window.removeEventListener('focus', tick) }
  }, [load])
  // Агент начал или закончил ход — возможно, он только что запустил или остановил сервер.
  const lastRunning = useRef(running)
  useEffect(() => {
    if (lastRunning.current === running) return
    lastRunning.current = running
    void load(true)
  }, [running, load])

  const chooseScope = (value: 'project' | 'all') => {
    setScopeChoice(value)
    writeSynced(SCOPE_KEY, value)
  }

  const stop = async (item: Item) => {
    const name = title(item)
    const question = item.kind === 'container'
      ? `Остановить контейнер «${item.name}»?`
      : `Остановить «${name}» (PID ${item.pid})?\n\nВместе с ним остановятся его дочерние процессы.${item.launcher.kind === 'webapp' ? ' Его запустил агент — если агент ещё работает с этим сервером, он увидит ошибку.' : ''}`
    if (!confirm(question)) return
    const label = item.kind === 'container' ? `c:${item.id}` : `p:${item.pid}`
    setBusy(label)
    try {
      await api('/api/services/stop', { method: 'POST', json: { path: key === '*' ? null : key, ...(item.kind === 'container' ? { container: item.id } : { pid: item.pid }) } })
      toast(`Остановлено: ${name}`)
    } catch (e: any) {
      toast(e.message)
    } finally {
      setBusy(null)
      void load(true)
    }
  }

  const items: Item[] = shown ? [...shown.processes.filter((p) => !p.system), ...shown.containers] : []
  const system = shown?.processes.filter((p) => p.system) ?? []
  const groups = scope === 'all'
    ? [...new Set(items.map((i) => i.project))].sort((a, b) => baseName(a).localeCompare(baseName(b))).map((project) => ({ project, items: items.filter((i) => i.project === project) }))
    : [{ project: key, items }]

  return (
    <section aria-label="Службы проекта" className="git-panel flex h-full min-h-0 min-w-0 flex-col">
      <header className="pt-safe flex min-h-12 shrink-0 items-center gap-2 border-b border-line px-2">
        <Server size={17} className="ml-1 shrink-0 text-accent" />
        <span className="flex-1 text-sm font-medium">Службы</span>
        <div role="radiogroup" aria-label="Какие службы показывать" className="flex shrink-0 rounded-lg border border-line p-0.5 text-xs">
          {([['project', 'Проект'], ['all', 'Все']] as const).map(([value, label]) => (
            <button key={value} role="radio" aria-checked={scope === value} disabled={value === 'project' && !chatFolder}
              title={value === 'project' ? (chatFolder ? `Только папка чата: ${chatFolder}` : 'У открытого чата нет папки проекта') : 'Все проекты на ПК'}
              onClick={() => chooseScope(value)} className={`rounded-md px-2.5 py-1 ${scope === value ? 'bg-surface2 text-fg' : 'text-muted hover:text-fg'}`}>{label}</button>
          ))}
        </div>
        <button title="Обновить" aria-label="Обновить" onClick={() => void load()} className={iconButton}><RefreshCw size={15} className={loading ? 'animate-spin' : ''} /></button>
        <button title="Закрыть панель" aria-label="Закрыть панель" onClick={onClose} className={iconButton}><X size={19} /></button>
      </header>
      <div className="shrink-0 truncate border-b border-line px-3 py-1.5 text-[11px] text-faint" title={scope === 'project' ? key : shown?.roots.join(', ')}>
        {scope === 'project' ? <>Проект <span className="text-muted">{baseName(key)}</span> · {key}</> : <>Все проекты в {shown?.roots.join(', ') || '…'}</>}
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain p-2">
        {error && <p role="alert" className="mb-2 rounded-lg border border-bad/40 bg-bad/10 px-3 py-2 text-xs whitespace-pre-wrap text-bad">{error}</p>}
        {!shown && !error && <div className="flex items-center justify-center gap-2 py-16 text-sm text-faint">{spinner(18)} Поиск запущенных служб…</div>}
        {shown && items.length === 0 && <div className="flex flex-col items-center gap-2 px-6 py-14 text-center">
          <Server size={30} strokeWidth={1.3} className="text-faint" />
          <p className="text-sm text-muted">{scope === 'project' ? 'В этом проекте сейчас ничего не запущено' : 'В проектах сейчас ничего не запущено'}</p>
          <p className="text-xs leading-relaxed text-faint">Здесь появятся локальные серверы проекта — запущенные агентом или вами: <span className="font-mono">npm run dev</span>, <span className="font-mono">uvicorn</span>, <span className="font-mono">python -m http.server</span>, контейнеры docker compose.</p>
        </div>}
        {groups.filter((g) => g.items.length).map((group) => <section key={group.project} className="mb-3">
          {scope === 'all' && <h3 className="truncate px-1 pt-1 pb-1.5 text-[11px] font-medium tracking-wide text-faint uppercase" title={group.project}>{baseName(group.project)} · {group.items.length}</h3>}
          <div className="space-y-2">
            {group.items.map((item) => <ServiceCard key={item.kind === 'container' ? item.id : `${item.pid}:${item.started}`} item={item}
              busy={busy === (item.kind === 'container' ? `c:${item.id}` : `p:${item.pid}`)} disabled={!!busy} onStop={() => stop(item)} />)}
          </div>
        </section>)}

        {system.length > 0 && <section className="mt-2 border-t border-line/60 pt-2">
          <button onClick={() => setShowSystem(!showSystem)} aria-expanded={showSystem} className="flex w-full items-center gap-1.5 rounded-md px-1 py-1 text-left text-[11px] text-faint hover:text-fg">
            <ChevronRight size={12} className={`transition-transform ${showSystem ? 'rotate-90' : ''}`} />
            <Lock size={11} /> Служебные процессы WebApp · {system.length}
          </button>
          {showSystem && system.map((p) => <div key={p.pid} className="flex items-center gap-2 px-2 py-1.5 text-xs text-muted" title={p.cmdline}>
            <Lock size={12} className="shrink-0 text-faint" />
            <span className="min-w-0 flex-1 truncate">{p.role} <span className="text-faint">· {p.name} · PID {p.pid}</span></span>
            <span className="shrink-0 font-mono text-[11px] text-faint">{p.ports.map((x) => `:${x.port}`).join(' ')}</span>
          </div>)}
        </section>}
        {shown?.docker === 'off' && <p className="mt-3 px-1 text-[11px] text-faint">Docker не запущен — контейнеры не проверялись.</p>}
      </div>
    </section>
  )
}

function ServiceCard({ item, busy, disabled, onStop }: { item: Item; busy: boolean; disabled: boolean; onStop: () => void }) {
  const [details, setDetails] = useState(false)
  const web = item.ports.find((p) => p.http)
  return <div className="rounded-xl border border-line bg-surface px-3 py-2.5">
    <div className="flex items-start gap-2.5">
      <span className="relative mt-1 flex h-2.5 w-2.5 shrink-0" title="Работает">
        <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-ok/40" />
        <span className="relative inline-flex h-2.5 w-2.5 rounded-full bg-ok" />
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex min-w-0 items-center gap-1.5">
          {item.kind === 'container' && <Container size={14} className="shrink-0 text-info" />}
          <span className="truncate text-sm font-medium">{title(item)}</span>
        </div>
        <div className="mt-0.5 truncate text-[11px] text-faint">
          {item.kind === 'container'
            ? [item.image, item.compose && `compose: ${item.compose}`, item.status].filter(Boolean).join(' · ')
            : [launcherText(item), timeAgo(item.started * 1000), item.name, `PID ${item.pid}`].join(' · ')}
        </div>
      </div>
      {web && <button disabled={disabled} onClick={() => openInBrowser(portUrl(web))} title={`Открыть ${portUrl(web)} во встроенном браузере`}
        className="flex shrink-0 items-center gap-1 rounded-md border border-line px-2 py-1 text-xs hover:bg-surface2"><Globe size={13} /> Открыть</button>}
      {web && onThisPc && <a href={portUrl(web)} target="_blank" rel="noreferrer" title="Открыть в этом браузере" className="shrink-0 rounded-md p-1.5 text-muted hover:bg-surface2 hover:text-fg"><ExternalLink size={14} /></a>}
      <button disabled={disabled} onClick={onStop} title="Остановить" aria-label={`Остановить ${title(item)}`} className="shrink-0 rounded-md p-1.5 text-muted hover:bg-bad/10 hover:text-bad">
        {busy ? spinner(14) : <Square size={13} className="fill-current" />}
      </button>
    </div>

    <div className="mt-2 flex flex-wrap gap-1.5 pl-5">
      {item.ports.map((port) => {
        const label = <>
          <span className="font-mono">:{port.port}</span>
          {port.http && <span className={port.http.status < 400 ? 'text-ok' : 'text-warn'}>{port.http.scheme.toUpperCase()} {port.http.status}</span>}
          {port.network && <Network size={11} className="text-warn" />}
        </>
        const hint = `${port.hosts.join(', ')}${port.network ? ' · доступен из локальной сети' : ' · только с рабочего ПК'}`
        return port.http
          ? <button key={port.port} disabled={disabled} onClick={() => openInBrowser(portUrl(port))} title={`${hint}\nОткрыть во встроенном браузере`}
            className="flex items-center gap-1.5 rounded-md bg-surface2 px-2 py-0.5 text-[11px] hover:bg-line">{label}</button>
          : <span key={port.port} title={hint} className="flex items-center gap-1.5 rounded-md bg-surface2 px-2 py-0.5 text-[11px] text-muted">{label}</span>
      })}
    </div>

    {item.kind === 'process' && item.cmdline && <button onClick={() => setDetails(!details)} aria-expanded={details} title={details ? 'Свернуть' : 'Показать команду и папку'}
      className={`mt-2 ml-5 block w-[calc(100%-1.25rem)] rounded-md bg-code px-2 py-1 text-left font-mono text-[11px] text-muted ${details ? 'break-all whitespace-pre-wrap' : 'truncate'}`}>
      {item.cmdline}
      {details && item.cwd && <span className="mt-1 block font-sans text-faint">Папка: {item.cwd}</span>}
    </button>}
  </div>
}
