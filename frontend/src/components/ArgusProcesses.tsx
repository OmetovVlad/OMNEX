import { useEffect, useRef, useState } from 'react'
import { ArrowLeft, Loader2, Lock, RefreshCw, Search, X } from '../lib/icons'
import { fetchArgusProcesses, stopArgusProcess, type ArgusProcess } from '../lib/argus'
import { usePcName } from '../lib/pc'
import { toast } from '../store'

const iconButton = 'shrink-0 rounded-md p-2 text-muted hover:bg-surface2 hover:text-fg disabled:opacity-50'
const memory = (mib: number) => mib >= 1024 ? `${(mib / 1024).toLocaleString('ru-RU', { maximumFractionDigits: 1 })} ГБ` : `${Math.round(mib)} МБ`

function ConfirmStop({ target, onCancel, onStop }: {
  target: ArgusProcess; onCancel: () => void; onStop: () => void
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const pc = usePcName()
  useEffect(() => {
    const dialog = ref.current!
    dialog.showModal()
    return () => dialog.close()
  }, [])
  return <dialog ref={ref} aria-labelledby="process-stop-title" onCancel={onCancel}
    className="m-auto w-[min(360px,calc(100%-2rem))] space-y-3 rounded-xl border border-line bg-bg p-4 text-sm text-fg shadow-xl backdrop:bg-black/50">
    <h3 id="process-stop-title" className="font-semibold wrap-anywhere">Завершить {target.name} (PID {target.pid})?</h3>
    <p className="text-muted">Omnex принудительно завершит этот процесс на ПК «{pc}». Несохранённые данные могут быть потеряны.</p>
    <div className="flex flex-wrap justify-end gap-2">
      <button className="rounded-lg border border-line px-3 py-2 hover:bg-surface2" onClick={onCancel}>Отмена</button>
      <button className="rounded-lg border border-bad/50 bg-bad/10 px-3 py-2 font-medium text-bad hover:bg-bad/20" onClick={onStop}>Завершить процесс</button>
    </div>
  </dialog>
}

/** Список фиксируется до обновления, чтобы строки не менялись местами во время выбора. */
export function ArgusProcesses({ initialFilter, onBack, onClose }: {
  initialFilter: string; onBack: () => void; onClose: () => void
}) {
  const [query, setQuery] = useState(initialFilter)
  const [rows, setRows] = useState<ArgusProcess[]>([])
  const [target, setTarget] = useState<ArgusProcess | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [stopping, setStopping] = useState<number | null>(null)
  const [revision, setRevision] = useState(0)
  const busy = loading || stopping !== null

  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    fetchArgusProcesses(signal).then((data) => {
      if (!signal.aborted) setRows(data)
    }).catch((e: Error) => {
      if (!signal.aborted) { setRows([]); setError(e.message) }
    }).finally(() => { if (!signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [revision])

  const refresh = () => {
    setError('')
    setLoading(true)
    setRevision((n) => n + 1)
  }
  const stop = async (item: ArgusProcess) => {
    setTarget(null)
    setStopping(item.pid)
    try {
      await stopArgusProcess(item)
      toast(`Процесс ${item.name} (PID ${item.pid}) завершён`)
      refresh()
    } catch (e) {
      setError((e as Error).message)
    } finally { setStopping(null) }
  }
  const term = query.trim().toLowerCase()
  const matches = rows.filter((p) => !term || String(p.pid) === term ||
    (query === initialFilter ? p.name.toLowerCase() === term : p.name.toLowerCase().includes(term)))

  return <section aria-label="Процессы Argus" className="flex h-full min-h-0 min-w-0 flex-col">
    <header className="pt-safe flex min-h-12 shrink-0 items-center gap-2 border-b border-line px-2">
      <button aria-label="Назад к нагрузке" title="Назад к нагрузке" onClick={onBack} className={iconButton}><ArrowLeft size={17} /></button>
      <h2 className="min-w-0 flex-1 truncate text-sm font-medium">Процессы <span className="text-muted">· {matches.length}</span></h2>
      <button aria-label="Обновить список" title="Обновить список" disabled={busy} onClick={refresh} className={iconButton}>
        <RefreshCw size={15} className={loading ? 'animate-spin' : ''} />
      </button>
      <button aria-label="Закрыть панель" title="Закрыть панель" onClick={onClose} className={iconButton}><X size={19} /></button>
    </header>
    <div className="space-y-2 border-b border-line p-3">
      <div className="flex items-center gap-2 rounded-lg border border-line px-2 focus-within:border-accent">
        <Search size={15} className="shrink-0 text-muted" />
        <input aria-label="Имя или PID" placeholder="Имя или PID" value={query} onChange={(e) => setQuery(e.target.value)}
          className="min-w-0 flex-1 bg-transparent py-2 text-sm outline-none" />
        {query && <button aria-label="Сбросить поиск" onClick={() => setQuery('')} className={iconButton}><X size={14} /></button>}
      </div>
      <p className="text-xs text-muted">Текущий сеанс Windows · по расходу памяти</p>
      {error && <p role="alert" className="text-sm text-bad">{error}</p>}
    </div>
    <div className="min-h-0 flex-1 overflow-y-auto px-3 pb-3">
      {loading && <p className="py-4 text-sm text-muted" role="status">Обновляем список…</p>}
      {!loading && !error && !matches.length && <p className="py-4 text-sm text-muted">Подходящих процессов нет.</p>}
      <ul className="divide-y divide-line">
        {matches.map((p) => <li key={p.pid + '-' + p.started} className="flex items-center gap-2 py-2.5">
          <div className="min-w-0 flex-1">
            <div className="truncate text-sm" title={p.name}>{p.name}</div>
            <div className="text-xs text-muted tabular-nums">PID {p.pid} · {memory(p.memoryMiB)}</div>
          </div>
          {p.blocked
            ? <span className="flex max-w-[46%] items-center gap-1 text-xs text-muted"><Lock size={12} className="shrink-0" /> {p.blocked}</span>
            : <button disabled={busy} aria-label={`Завершить ${p.name}, PID ${p.pid}`} onClick={() => setTarget(p)}
                className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-line px-2.5 py-2 text-xs hover:bg-bad/10 hover:text-bad disabled:opacity-50">
              {stopping === p.pid && <Loader2 className="animate-spin" size={13} />} Завершить
            </button>}
        </li>)}
      </ul>
    </div>
    {target && <ConfirmStop target={target} onCancel={() => setTarget(null)} onStop={() => void stop(target)} />}
  </section>
}
