import { ArrowDownToLine, ChevronRight, CircleCheck, ExternalLink, Gauge, ListTree, Loader2, MessageSquarePlus, Monitor, Play, RefreshCw, TriangleAlert, X } from '../lib/icons'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import {
  fetchArgusRelease, fetchArgusSnapshot, installArgus, launchArgus, loadArgus, newerVersion, saveArgus, useArgus,
  type ArgusInstall, type ArgusOverview, type ArgusProgram, type ArgusSnapshot, type ArgusSort, type ArgusStatus,
} from '../lib/argus'
import { setComposerDraft } from '../lib/composer-insert'
import { usePcName } from '../lib/pc'
import { newSession, toast, useChatFolder, useStore } from '../store'
import { isMobile } from './Sheet'
import { ArgusProcesses } from './ArgusProcesses'

const POLL_MS = 2000
const HISTORY = 60 // точек на мини-графике: 2 минуты при опросе раз в 2 с
const iconButton = 'shrink-0 rounded-md p-2 text-muted hover:bg-surface2 hover:text-fg'
const BUTTON = 'inline-flex items-center gap-1.5 rounded-lg border border-line px-3 py-1.5 text-sm text-fg hover:bg-surface2 disabled:opacity-50'
const PRIMARY = 'inline-flex items-center gap-1.5 rounded-lg bg-accent px-3 py-1.5 text-sm font-medium text-on-accent hover:bg-accent-hi disabled:opacity-60'
const ASK_PROMPT = 'Посмотри через инструменты Argus, что сейчас нагружает этот компьютер и что было за последний час. Объясни простыми словами, есть ли проблема и что с ней сделать.'

// --- форматирование ---
const num = (value: number, digits = 1) => value.toLocaleString('ru-RU', { maximumFractionDigits: digits })
const pct = (value: number | null | undefined) => value == null ? '—' : `${num(value, value < 10 ? 1 : 0)}%`
const mem = (mib: number | null | undefined) => mib == null ? '—' : mib >= 1024 ? `${num(mib / 1024)} ГБ` : `${num(mib, 0)} МБ`
const rate = (kib: number | null | undefined) => kib == null ? '—' : kib >= 1024 ? `${num(kib / 1024)} МБ/с` : `${num(kib, 0)} КБ/с`
const program = (name: string) => name.replace(/\.exe$/i, '')
const sum = (values: (number | null | undefined)[]) => values.reduce<number>((a, b) => a + (b ?? 0), 0)
const peak = (values: (number | null | undefined)[]) => values.reduce<number | null>((a, b) => b == null ? a : Math.max(a ?? 0, b), null)

/** Полоска нагрузки: цвет говорит о тяжести только вместе с числом рядом. */
const severity = (percent: number) => percent >= 95 ? 'bg-bad' : percent >= 85 ? 'bg-warn' : 'bg-accent'

// --- мини-график ---
type Series = number[]

function Sparkline({ values, max, format, label }: { values: Series; max?: number; format: (v: number) => string; label: string }) {
  const [hover, setHover] = useState<number | null>(null)
  const ref = useRef<SVGSVGElement>(null)
  const W = 120, H = 32, PAD = 4
  if (values.length < 2) return <div className="h-8" aria-hidden="true" />
  const top = Math.max(max ?? 0, ...values, 1e-9)
  const x = (i: number) => PAD + (i / (HISTORY - 1)) * (W - PAD * 2)
  const offset = HISTORY - values.length
  const y = (v: number) => H - PAD - (Math.max(0, v) / top) * (H - PAD * 2)
  const path = values.map((v, i) => `${i ? 'L' : 'M'}${x(i + offset).toFixed(1)},${y(v).toFixed(1)}`).join('')
  const area = `${path}L${x(HISTORY - 1)},${H - PAD}L${x(offset)},${H - PAD}Z`
  const last = values.length - 1
  const shown = hover ?? last
  const ago = (last - shown) * POLL_MS / 1000
  const move = (clientX: number) => {
    const box = ref.current?.getBoundingClientRect()
    if (!box) return
    const i = Math.round(((clientX - box.left) / box.width * W - PAD) / (W - PAD * 2) * (HISTORY - 1)) - offset
    setHover(Math.max(0, Math.min(last, i)))
  }
  const low = Math.min(...values), high = Math.max(...values)
  return <div className="relative">
    <svg ref={ref} viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" className="h-8 w-full touch-none overflow-visible"
      role="img" aria-label={`${label} за ${Math.round(values.length * POLL_MS / 1000)} с: от ${format(low)} до ${format(high)}`}
      onPointerMove={(e) => move(e.clientX)} onPointerLeave={() => setHover(null)}>
      {/* Базовая линия на всю ширину: видно, что график копится справа налево, 2 минуты. */}
      <line x1={PAD} x2={W - PAD} y1={H - PAD} y2={H - PAD} stroke="currentColor" strokeWidth={1} vectorEffect="non-scaling-stroke" className="text-line" />
      <path d={area} fill="currentColor" fillOpacity={0.12} className="text-muted" />
      <path d={path} fill="none" stroke="currentColor" strokeWidth={2} vectorEffect="non-scaling-stroke"
        strokeLinejoin="round" strokeLinecap="round" className="text-muted" />
      {hover != null && <line x1={x(hover + offset)} x2={x(hover + offset)} y1={0} y2={H} stroke="currentColor" strokeWidth={1} vectorEffect="non-scaling-stroke" className="text-line" />}
    </svg>
    {/* Точка — отдельно от растянутого SVG, чтобы оставаться круглой. */}
    <span aria-hidden="true" className="pointer-events-none absolute size-2 -translate-x-1/2 -translate-y-1/2 rounded-full bg-accent ring-2 ring-bg"
      style={{ left: `${x(shown + offset) / W * 100}%`, top: `${y(values[shown]) / H * 100}%` }} />
    {hover != null && <span className="pointer-events-none absolute -top-5 right-0 rounded bg-surface2 px-1.5 py-0.5 text-[11px] text-fg tabular-nums">
      {format(values[hover])}{ago ? ` · ${num(ago, 0)} с назад` : ' · сейчас'}
    </span>}
  </div>
}

function Tile({ label, value, detail, children }: { label: string; value: string; detail?: ReactNode; children?: ReactNode }) {
  return <div className="min-w-0 rounded-xl border border-line bg-bg p-3">
    <div className="text-xs text-muted">{label}</div>
    <div className="mt-0.5 text-xl font-semibold tabular-nums">{value}</div>
    {detail && <div className="truncate text-xs text-muted tabular-nums" title={typeof detail === 'string' ? detail : undefined}>{detail}</div>}
    {children && <div className="mt-2">{children}</div>}
  </div>
}

function Meter({ percent, label }: { percent: number; label: string }) {
  return <div role="meter" aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(percent)}
    className="mb-2 h-1.5 overflow-hidden rounded-full bg-accent/20">
    <div className={`h-full rounded-full ${severity(percent)}`} style={{ width: `${Math.min(100, Math.max(0, percent))}%` }} />
  </div>
}

// --- данные ---
type History = { cpu: Series; memory: Series; gpu: Series; disk: Series; network: Series }
const emptyHistory = (): History => ({ cpu: [], memory: [], gpu: [], disk: [], network: [] })

function readings(o: ArgusOverview) {
  const gpu = (o.gpus ?? []).reduce<NonNullable<ArgusOverview['gpus']>[number] | null>((best, g) => !best || (g.usagePercent ?? 0) > (best.usagePercent ?? 0) ? g : best, null)
  const disks = o.disks ?? []
  const nics = o.networkAdapters ?? []
  return {
    cpu: o.cpu?.usagePercent ?? 0,
    memory: o.memory?.usedPercent ?? 0,
    gpu,
    disk: peak(disks.map((d) => d.activePercent)),
    diskRead: sum(disks.map((d) => d.readKiBps)),
    diskWrite: sum(disks.map((d) => d.writeKiBps)),
    rx: sum(nics.map((n) => n.receiveKiBps)),
    tx: sum(nics.map((n) => n.sendKiBps)),
  }
}

const push = (series: Series, value: number) => [...series.slice(-(HISTORY - 1)), value]

const SORTS: [ArgusSort, string][] = [['cpu', 'ЦП'], ['memory', 'Память'], ['gpu', 'GPU'], ['disk', 'Диск'], ['network', 'Сеть']]

function programValue(p: ArgusProgram, sort: ArgusSort): number {
  switch (sort) {
    case 'cpu': return p.cpuPercent ?? 0
    case 'memory': return p.memoryMiB ?? 0
    case 'gpu': return p.gpuPercent ?? 0
    case 'disk': return (p.diskReadKiBps ?? 0) + (p.diskWriteKiBps ?? 0)
    case 'network': return p.networkKiBps ?? 0
  }
}

function programText(p: ArgusProgram, sort: ArgusSort) {
  const v = programValue(p, sort)
  return sort === 'cpu' || sort === 'gpu' ? pct(v) : sort === 'memory' ? mem(v) : rate(v)
}

function Programs({ programs, sort, setSort, totalMiB, note, onProcesses }: {
  programs: ArgusProgram[]; sort: ArgusSort; setSort: (s: ArgusSort) => void; totalMiB?: number; note?: string
  onProcesses: (name: string) => void
}) {
  const values = programs.map((p) => programValue(p, sort))
  // Проценты — от всей машины; память — от всей памяти; диск и сеть — от самой нагруженной программы.
  const scale = sort === 'cpu' || sort === 'gpu' ? 100 : sort === 'memory' ? (totalMiB || Math.max(...values, 1)) : Math.max(...values, 1e-9)
  return <section aria-label="Нагрузка по программам" className="space-y-2">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h3 className="text-sm font-medium">Программы</h3>
      <div role="radiogroup" aria-label="Сортировать по" className="flex rounded-lg border border-line p-0.5 text-xs">
        {SORTS.map(([value, label]) => <button key={value} role="radio" aria-checked={sort === value} onClick={() => setSort(value)}
          className={`rounded-md px-2 py-1 ${sort === value ? 'bg-surface2 text-fg' : 'text-muted hover:text-fg'}`}>{label}</button>)}
      </div>
    </div>
    {sort === 'network' && note && <p className="text-xs text-muted">Трафик по программам Argus видит только с правами администратора или со своей привилегированной службой.</p>}
    <ol className="space-y-2">
      {programs.map((p, i) => <li key={p.name} className="min-w-0">
        <button type="button" className="flex w-full items-center gap-2 rounded-md py-1 text-left text-sm hover:bg-surface2"
          aria-label={`Процессы ${p.name}`} onClick={() => onProcesses(p.name)}>
          <span className="min-w-0 flex-1 truncate" title={p.name}>{program(p.name)}</span>
          {(p.processes ?? 0) > 1 && <span className="meta shrink-0">×{p.processes}</span>}
          <span className="shrink-0 tabular-nums">{programText(p, sort)}</span>
          <ChevronRight size={14} className="shrink-0 text-muted" />
        </button>
        <div className="mt-1 h-1 overflow-hidden rounded-full bg-surface2" aria-hidden="true">
          <div className="h-full rounded-full bg-accent" style={{ width: `${Math.min(100, values[i] / scale * 100)}%` }} />
        </div>
      </li>)}
    </ol>
    {!programs.length && <p className="text-sm text-muted">Нет данных.</p>}
  </section>
}

// --- состояния без данных ---
const STATES: Record<string, { title: string; text: string }> = {
  stopped: { title: 'Argus не запущен', text: 'Виджет берёт данные у запущенного Argus. Его можно держать свёрнутым в трее.' },
  access_off: { title: 'Включите доступ для ИИ в Argus', text: 'Это нужно один раз. Argus отдаёт данные только на чтение и только программам этого пользователя Windows.' },
  starting: { title: 'Argus запускается', text: 'Первые замеры появятся через пару секунд.' },
  busy: { title: 'Argus занят', text: 'Он отвечает другому клиенту — повторим автоматически.' },
  updating: { title: 'Argus обновляется', text: 'Данные вернутся после обновления.' },
  outdated: { title: 'Перезапустите Argus', text: 'Запущенный Argus старее установленного файла. Закройте его в трее и запустите снова.' },
  denied: { title: 'Argus не отвечает Omnex', text: 'Argus отвечает только программам того же пользователя Windows без песочницы. Запустите Omnex и Argus от одного пользователя.' },
  error: { title: 'Argus не ответил', text: '' },
}

function Unavailable({ state, message, status }: { state: string; message: string; status: ArgusStatus }) {
  const [busy, setBusy] = useState(false)
  const info = STATES[state] ?? STATES.error
  const run = async (window: boolean) => {
    setBusy(true)
    try { await launchArgus(window) } catch (e) { toast((e as Error).message) } finally { setBusy(false) }
  }
  const waiting = state === 'starting' || state === 'busy' || state === 'updating'
  return <div className="space-y-3 rounded-xl border border-line bg-bg p-4">
    <div className="flex items-center gap-2 font-medium">
      {waiting ? <Loader2 size={16} className="animate-spin text-muted" /> : <TriangleAlert size={16} className="text-warn" />}
      {info.title}
    </div>
    <p className="text-sm text-muted">{info.text || message}</p>
    {state === 'access_off' && <ol className="list-decimal space-y-1 pl-5 text-sm text-muted">
      <li>Откройте окно Argus кнопкой ниже или из трея.</li>
      <li>«Настройки» → «Доступ для ИИ».</li>
      <li>Включите «Разрешить доступ ИИ-клиентам». Виджет обновится сам.</li>
    </ol>}
    <div className="flex flex-wrap gap-2">
      {state === 'stopped' && <button className={PRIMARY} disabled={busy} onClick={() => void run(false)}><Play size={14} /> Запустить в трее</button>}
      {(state === 'stopped' || state === 'access_off' || state === 'outdated') && status.app &&
        <button className={state === 'access_off' ? PRIMARY : BUTTON} disabled={busy} onClick={() => void run(true)}><Monitor size={14} /> Открыть окно Argus</button>}
    </div>
  </div>
}

// --- установка ---
function Progress({ job }: { job: ArgusInstall }) {
  const text = job.stage === 'prepare' ? 'Проверяем релиз на GitHub…'
    : job.stage === 'download' ? `Скачиваем Argus ${job.version ?? ''}… ${Math.round(job.progress * 100)}%`
    : job.stage === 'setup' ? 'Установщик запущен на ПК: подтвердите права администратора и нажмите «Установить».'
    : job.stage === 'done' ? 'Готово, запускаем Argus в трее…'
    : `Не получилось: ${job.error}`
  return <div className="space-y-2" role="status">
    <p className={`text-sm ${job.stage === 'error' ? 'text-bad' : 'text-muted'}`}>{text}</p>
    {(job.stage === 'download' || job.stage === 'prepare') && <div className="h-1.5 overflow-hidden rounded-full bg-accent/20">
      <div className="h-full rounded-full bg-accent transition-[width]" style={{ width: `${Math.max(3, job.progress * 100)}%` }} />
    </div>}
  </div>
}

export function ArgusSetup({ status }: { status: ArgusStatus }) {
  const pc = usePcName()
  const job = status.install
  const working = job && (job.stage === 'prepare' || job.stage === 'download')
  const install = async (mode: ArgusInstall['mode']) => {
    try { await installArgus(mode) } catch (e) { toast((e as Error).message) }
  }
  return <div className="space-y-3">
    <p className="text-sm text-muted">
      Виджет показывает загрузку ПК «{pc}» по данным <a className="text-fg underline underline-offset-2" href={status.homepage} target="_blank" rel="noopener noreferrer">Argus</a> —
      открытого диспетчера задач для Windows. Argus ставится на этот ПК; выберите, как:
    </p>
    <div className="grid gap-2">
      <div className="space-y-2 rounded-xl border border-line bg-bg p-3">
        <div className="font-medium">Только виджет</div>
        <p className="text-sm text-muted">Портативный Argus в папке Omnex. Работает в трее, без прав администратора, без ярлыков в меню «Пуск». Около 60 МБ.</p>
        <button className={PRIMARY} disabled={!!working} onClick={() => void install('portable')}><ArrowDownToLine size={14} /> Скачать портативный</button>
      </div>
      <div className="space-y-2 rounded-xl border border-line bg-bg p-3">
        <div className="font-medium">Виджет и приложение Argus</div>
        <p className="text-sm text-muted">Полная установка: окно диспетчера задач, меню «Пуск», обновления внутри Argus. Установщик попросит права администратора — подтвердить нужно на самом ПК.</p>
        <button className={BUTTON} disabled={!!working} onClick={() => void install('setup')}><ArrowDownToLine size={14} /> Скачать установщик</button>
      </div>
    </div>
    {job && <Progress job={job} />}
    <p className="meta">Файлы берутся из релизов github.com/Ray-lea/Argus и проверяются по SHA-256. Argus — сторонний проект (AGPL-3.0), Omnex с ним не связан.</p>
  </div>
}

// --- панель ---
export function ArgusPanel({ onClose }: { onClose: () => void }) {
  const status = useArgus((s) => s.status)
  const [snap, setSnap] = useState<ArgusSnapshot | null>(null)
  const [sort, setSort] = useState<ArgusSort>('cpu')
  const [processFilter, setProcessFilter] = useState<string | null>(null)
  const [history, setHistory] = useState<History>(emptyHistory)
  const [release, setRelease] = useState<string | null>(null)
  const chatFolder = useChatFolder()
  const engine = useStore((s) => s.engine)
  const hasApp = !!status?.app
  const job = status?.install?.stage

  useEffect(() => { void loadArgus() }, [])
  // Пока скачивается — показываем прогресс; пока открыт установщик — ждём, когда появится установленный Argus.
  const installed = status?.app?.kind === 'installed'
  useEffect(() => {
    const delay = job === 'prepare' || job === 'download' ? 800 : job === 'setup' && !installed ? 3000 : 0
    if (!delay) return
    const timer = window.setInterval(() => void loadArgus(), delay)
    return () => clearInterval(timer)
  }, [job, installed])

  useEffect(() => {
    if (!hasApp || processFilter !== null) return
    let stopped = false
    let controller: AbortController | null = null
    let timer = 0
    let lastState: string | null = null
    const tick = async () => {
      if (stopped) return
      if (document.visibilityState === 'visible') {
        controller = new AbortController()
        try {
          const next = await fetchArgusSnapshot(sort, controller.signal)
          if (stopped) return
          setSnap(next)
          if (next.state === 'ok') {
            const r = readings(next.overview)
            setHistory((h) => ({ cpu: push(h.cpu, r.cpu), memory: push(h.memory, r.memory), gpu: push(h.gpu, r.gpu?.usagePercent ?? 0),
              disk: push(h.disk, r.disk ?? 0), network: push(h.network, r.rx + r.tx) }))
          }
          // Запустили Argus из трея или включили доступ — обновить кнопки и «запущен».
          if (next.state !== lastState) void loadArgus()
          lastState = next.state
        } catch (e) {
          if (!stopped && (e as Error).name !== 'AbortError') setSnap({ state: 'error', message: (e as Error).message })
        }
      }
      if (!stopped) timer = window.setTimeout(() => void tick(), POLL_MS)
    }
    void tick()
    return () => { stopped = true; controller?.abort(); clearTimeout(timer) }
  }, [hasApp, sort, processFilter])

  useEffect(() => {
    if (status?.app?.kind !== 'portable') return
    fetchArgusRelease().then((r) => setRelease(r.version)).catch(() => {})
  }, [status?.app?.kind])

  const ask = async () => {
    await newSession(chatFolder, engine)
    const sid = useStore.getState().current
    if (sid) setComposerDraft(sid, ASK_PROMPT)
    if (isMobile()) onClose()
  }
  const toggle = async (values: Parameters<typeof saveArgus>[0]) => {
    try { await saveArgus(values) } catch (e) { toast((e as Error).message) }
  }
  const update = status?.app?.kind === 'portable' && newerVersion(release, status.app.version)

  if (processFilter !== null) {
    return <ArgusProcesses initialFilter={processFilter} onBack={() => setProcessFilter(null)} onClose={onClose} />
  }

  let body: ReactNode
  if (!status) body = <div className="flex items-center justify-center gap-2 py-16 text-sm text-faint"><Loader2 size={18} className="animate-spin" /> Загрузка…</div>
  else if (!status.supported) body = <p className="rounded-xl border border-line bg-bg p-4 text-sm text-muted">{status.reason}</p>
  else if (!status.app) body = <ArgusSetup status={status} />
  else if (!snap) body = <div className="flex items-center justify-center gap-2 py-16 text-sm text-faint"><Loader2 size={18} className="animate-spin" /> Спрашиваем Argus…</div>
  else if (snap.state !== 'ok') body = <Unavailable state={snap.state} message={snap.message} status={status} />
  else {
    const o = snap.overview
    const r = readings(o)
    const cpuDetail = [o.cpu?.packageCelsius != null && `${num(o.cpu.packageCelsius, 0)} °C`, o.cpu?.clockMHz && `${num(o.cpu.clockMHz / 1000)} ГГц`,
      o.processes?.count && `${o.processes.count} процессов`].filter(Boolean).join(' · ')
    body = <div className="space-y-4">
      <div className="grid grid-cols-[repeat(auto-fill,minmax(150px,1fr))] gap-2">
        <Tile label="Процессор" value={pct(r.cpu)} detail={cpuDetail || o.cpu?.name}>
          <Sparkline values={history.cpu} max={100} format={pct} label="Загрузка процессора" />
        </Tile>
        <Tile label="Память" value={pct(r.memory)} detail={`${mem(o.memory?.usedMiB)} из ${mem(o.memory?.totalMiB)}`}>
          <Meter percent={r.memory} label="Занято памяти" />
          <Sparkline values={history.memory} max={100} format={pct} label="Занятая память" />
        </Tile>
        {r.gpu && <Tile label="Видеокарта" value={pct(r.gpu.usagePercent)}
          detail={[r.gpu.dedicatedTotalMiB ? `${mem(r.gpu.dedicatedUsedMiB)} из ${mem(r.gpu.dedicatedTotalMiB)}` : r.gpu.name, r.gpu.celsius != null && `${num(r.gpu.celsius, 0)} °C`].filter(Boolean).join(' · ')}>
          <Sparkline values={history.gpu} max={100} format={pct} label="Загрузка видеокарты" />
        </Tile>}
        <Tile label="Диск" value={pct(r.disk)} detail={`чтение ${rate(r.diskRead)} · запись ${rate(r.diskWrite)}`}>
          <Sparkline values={history.disk} max={100} format={pct} label="Активность диска" />
        </Tile>
        <Tile label="Сеть" value={rate(r.rx + r.tx)} detail={`↓ ${rate(r.rx)} · ↑ ${rate(r.tx)}`}>
          <Sparkline values={history.network} format={rate} label="Сетевой трафик" />
        </Tile>
      </div>
      {!!o.suspectedLeaks?.length && <p className="flex items-start gap-2 rounded-lg border border-line bg-bg p-2.5 text-sm">
        <TriangleAlert size={15} className="mt-0.5 shrink-0 text-warn" />
        <span>Похоже на утечку ресурсов: {o.suspectedLeaks.slice(0, 3).map((l) => program(l.name)).join(', ')}.</span>
      </p>}
      <Programs programs={snap.top.programs ?? []} sort={sort} setSort={setSort} totalMiB={o.memory?.totalMiB} note={snap.top.note} onProcesses={setProcessFilter} />
      {status.mcp && <button className={BUTTON} onClick={() => void ask()}><MessageSquarePlus size={14} /> Спросить агента о нагрузке</button>}
    </div>
  }

  return <section aria-label="Argus" className="flex h-full min-h-0 min-w-0 flex-col">
    <header className="pt-safe flex min-h-12 shrink-0 items-center gap-2 border-b border-line px-2">
      <Gauge size={17} className="ml-1 shrink-0 text-accent" />
      <span className="flex-1 truncate text-sm font-medium">Argus</span>
      {snap?.state === 'ok' && <button className="inline-flex items-center gap-1.5 rounded-lg border border-line px-2 py-1.5 text-xs hover:bg-surface2"
        onClick={() => setProcessFilter('')}><ListTree size={14} /> Процессы</button>}
      {status?.app && <button title="Открыть окно Argus" aria-label="Открыть окно Argus" onClick={() => void launchArgus(true).catch((e) => toast(e.message))} className={iconButton}><ExternalLink size={15} /></button>}
      <button title="Обновить" aria-label="Обновить" onClick={() => { setSnap(null); void loadArgus() }} className={iconButton}><RefreshCw size={15} /></button>
      <button title="Закрыть панель" aria-label="Закрыть панель" onClick={onClose} className={iconButton}><X size={19} /></button>
    </header>
    <div className="min-h-0 flex-1 overflow-y-auto p-3">{body}</div>
    {status?.app && <footer className="shrink-0 space-y-2 border-t border-line px-3 py-2.5 text-sm">
      <label className="flex items-center justify-between gap-3">
        <span>MCP Argus для Claude и Codex</span>
        <input type="checkbox" className="h-4 w-4 shrink-0 accent-accent" checked={status.mcp} onChange={(e) => void toggle({ mcp: e.target.checked })} />
      </label>
      <label className="flex items-center justify-between gap-3">
        <span>Запускать Argus вместе с Omnex</span>
        <input type="checkbox" className="h-4 w-4 shrink-0 accent-accent" checked={status.autostart} onChange={(e) => void toggle({ autostart: e.target.checked })} />
      </label>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted">
        <CircleCheck size={13} className="text-ok" />
        <span>Argus {status.app.version ?? ''} · {status.app.kind === 'portable' ? 'портативный' : 'установлен'}{status.running ? ' · запущен' : ''}</span>
        {update && <button className="text-fg underline underline-offset-2" onClick={() => void installArgus('portable').catch((e) => toast(e.message))}>
          Обновить до {release}
        </button>}
      </div>
      {status.install?.stage === 'error' && <p className="text-xs text-bad">{status.install.error}</p>}
    </footer>}
  </section>
}
