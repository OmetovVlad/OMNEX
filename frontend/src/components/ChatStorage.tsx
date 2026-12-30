import { AlertTriangle, Check, HardDrive, Loader2 } from '../lib/icons'
import { useCallback, useEffect, useState } from 'react'
import { api } from '../api'
import { closeWindow } from '../lib/windows'
import { DeviceCache } from './DeviceCache'
import { Window, WindowBody } from './Window'

type Item = { engine: 'claude' | 'codex'; name: string; label: string; path: string; real: string; linked: boolean; exists: boolean; size: number }
type Job = { state: 'copying' | 'waiting' | 'switching' | 'cleanup' | 'done' | 'error'; root: string | null; done: number; total: number; error: string | null; leftovers: string[] }
type Info = { root: string | null; suggested: string; items: Item[]; drives: Record<string, { free: number; total: number }>; job: Job | null }

const ACTIVE = new Set(['copying', 'waiting', 'switching', 'cleanup'])
const STATE: Record<Job['state'], string> = {
  copying: 'Копирование…',
  waiting: 'Ждём, пока агенты закончат ответы…',
  switching: 'Переключение папок…',
  cleanup: 'Докопирование и удаление старой копии…',
  done: 'Готово',
  error: 'Ошибка',
}

function size(bytes: number) {
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(1)} ГБ`
  if (bytes >= 1024 ** 2) return `${Math.round(bytes / 1024 ** 2)} МБ`
  return `${Math.round(bytes / 1024)} КБ`
}

/** Окно «Хранилище чатов»: перенос истории Claude и Codex в другую папку (например, с диска C на D). */
export function ChatStorage() {
  const [info, setInfo] = useState<Info>()
  const [root, setRoot] = useState('')
  const [error, setError] = useState('')
  const [sending, setSending] = useState(false)
  const active = !!info?.job && ACTIVE.has(info.job.state)

  const load = useCallback(() => api<Info>('/api/storage').then((data) => {
    setInfo(data)
    setRoot((value) => value || data.root || data.suggested)
  }).catch((e) => setError(e.message)), [])

  useEffect(() => { load() }, [load])
  useEffect(() => {
    if (!active) return
    const timer = window.setInterval(load, 1500)
    return () => window.clearInterval(timer)
  }, [active, load])

  const move = async (target: string | null) => {
    const text = target
      ? `Перенести историю чатов в ${target}?\n\nНа старом месте останутся ссылки, поэтому Claude Desktop, Codex и CLI продолжат работать как раньше. Перед переключением WebApp дождётся окончания ответов агентов.`
      : 'Вернуть историю чатов в папки по умолчанию (в профиль пользователя)?'
    if (!window.confirm(text)) return
    setSending(true)
    setError('')
    try {
      await api('/api/storage/move', { method: 'POST', json: { root: target } })
      await load()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setSending(false)
    }
  }

  const job = info?.job
  const moved = info?.items.some((item) => item.linked)
  const total = info?.items.reduce((sum, item) => sum + item.size, 0) ?? 0
  return (
    <Window id="storage" title="Хранилище чатов" icon={<HardDrive size={16} />} onClose={() => closeWindow('storage')} mobile="sheet" size={{ w: 600, h: 620 }} min={{ w: 380, h: 320 }}>
      <WindowBody className="space-y-5 pt-4 text-[13px]">
        <DeviceCache />

        <section className="space-y-1.5">
          <h3 className="text-sm font-semibold">На компьютере</h3>
          <p className="text-muted">
            История чатов Claude и Codex по умолчанию лежит в профиле пользователя (обычно на диске C).
            Её можно перенести в любую папку: на старом месте останутся ссылки, и все программы продолжат работать как раньше.
          </p>
        </section>

        {!info && !error && <div className="flex items-center gap-2 text-muted"><Loader2 size={14} className="animate-spin" /> Подсчитываем размер папок…</div>}

        {info && <section className="space-y-2">
          <div className="flex items-baseline gap-2">
            <h3 className="text-sm font-semibold">Папки истории</h3>
            <span className="ml-auto text-xs text-faint">всего {size(total)}</span>
          </div>
          <div className="divide-y divide-line rounded-xl border border-line">
            {info.items.map((item) => (
              <div key={item.path} className="space-y-0.5 px-3 py-2">
                <div className="flex items-baseline gap-2">
                  <span className="min-w-0 flex-1 truncate">{item.label}</span>
                  <span className="shrink-0 text-xs text-faint">{size(item.size)}</span>
                </div>
                <div className="truncate font-mono text-[11px] text-faint" title={item.real}>{item.linked ? `${item.real}  ←  ${item.path}` : item.path}</div>
              </div>
            ))}
          </div>
          <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-faint">
            {Object.entries(info.drives).map(([drive, d]) => <span key={drive}>Свободно на {drive}: {size(d.free)} из {size(d.total)}</span>)}
          </div>
        </section>}

        {info && <section className="space-y-2">
          <h3 className="text-sm font-semibold">Новая папка</h3>
          <div className="flex gap-2">
            <input value={root} onChange={(e) => setRoot(e.target.value)} disabled={active || sending} spellCheck={false}
              placeholder={info.suggested} className="min-w-0 flex-1 rounded-lg border border-line bg-bg px-2.5 py-1.5 font-mono text-fg" />
            <button type="button" disabled={active || sending || !root.trim()} onClick={() => move(root.trim())}
              className="shrink-0 rounded-lg bg-accent px-3 py-1.5 text-on-accent disabled:opacity-50">Перенести</button>
          </div>
          <p className="text-xs text-faint">Внутри будут созданы папки claude\… и codex\…. Повторный перенос в другую папку тоже переносит данные и удаляет старую копию.</p>
          {moved && <button type="button" disabled={active || sending} onClick={() => move(null)}
            className="rounded-md px-1.5 py-0.5 text-xs text-muted hover:bg-surface2 hover:text-fg disabled:opacity-50">Вернуть в профиль пользователя</button>}
        </section>}

        {job && <section className="space-y-2 rounded-xl border border-line p-3">
          <div className="flex items-center gap-2">
            {ACTIVE.has(job.state) ? <Loader2 size={14} className="animate-spin text-accent" />
              : job.state === 'done' ? <Check size={14} className="text-accent" /> : <AlertTriangle size={14} className="text-danger" />}
            <span className="font-medium">{STATE[job.state]}</span>
            {job.root && <span className="min-w-0 flex-1 truncate text-right font-mono text-[11px] text-faint">{job.root}</span>}
          </div>
          {job.total > 0 && ACTIVE.has(job.state) && <>
            <div className="h-1.5 overflow-hidden rounded-full bg-surface2">
              <div className="h-full bg-accent transition-all" style={{ width: `${Math.min(100, (job.done / job.total) * 100)}%` }} />
            </div>
            <div className="text-xs text-faint">{size(job.done)} из {size(job.total)}</div>
          </>}
          {job.error && <p className="text-danger">{job.error}</p>}
          {job.leftovers.length > 0 && <p className="text-xs text-muted">
            Старая копия удалена не полностью (файлы заняты или не совпали) — проверьте и удалите вручную: {job.leftovers.join(', ')}
          </p>}
        </section>}

        {error && <p className="text-danger">{error}</p>}
      </WindowBody>
    </Window>
  )
}
