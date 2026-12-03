import { AlarmClock, AlertTriangle, ChevronRight, FolderOpen, Menu, Monitor, Pencil, Play, Plus, RefreshCw, Trash2 } from 'lucide-react'
import { Window } from './Window'
import { useState } from 'react'
import { Select } from './Dropdown'
import { api } from '../api'
import { baseName, when } from '../lib/format'
import { loadJobs, select, toast, toggleSidebar, useStore } from '../store'
import type { Engine, Job, Schedule } from '../types'
import { MODES } from './Composer'
import { UnreadBadge } from './UnreadBadge'

const DAYS = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс']
const AGENT: Record<Engine, string> = { claude: 'Claude', codex: 'Codex' }
type Filter = 'all' | Engine

function LastRun({ at }: { at: number | null }) {
  return at ? <span className="text-xs text-faint">последний запуск: {when(at)}</span> : <span className="text-xs text-faint">ещё не запускалось</span>
}

function SyncBanner() {
  const sync = useStore((s) => s.jobsSync)
  if (sync.state === 'idle') return null
  const map = {
    waiting: ['border-warn/30 bg-warn/5 text-warn', <RefreshCw key="i" size={14} />, 'Изменения сохранены — через пару секунд Claude Desktop перезапустится, чтобы их подхватить.'],
    restarting: ['border-accent/30 bg-accent/5 text-accent', <span key="i" className="spin-star">✻</span>, 'Перезапускаю Claude Desktop и применяю изменения…'],
    error: ['border-bad/30 bg-bad/5 text-bad', <AlertTriangle key="i" size={14} />, `Не удалось применить изменения в Desktop: ${sync.error}`],
  } as const
  const [cls, icon, text] = map[sync.state]
  return <div className={`flex items-start gap-2 rounded-xl border px-3.5 py-2.5 text-sm ${cls}`}><span className="mt-0.5">{icon}</span><span>{text}</span></div>
}

function Toggle({ on, onChange }: { on: boolean; onChange: (v: boolean) => void }) {
  return (
    <button
      role="switch"
      aria-checked={on}
      onClick={() => onChange(!on)}
      className={`relative h-5 w-9 shrink-0 rounded-full transition-colors ${on ? 'bg-accent' : 'bg-line'}`}
    >
      <span className={`absolute top-0.5 h-4 w-4 rounded-full bg-white transition-all ${on ? 'left-[18px]' : 'left-0.5'}`} />
    </button>
  )
}

const input = 'w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm outline-none placeholder:text-faint focus:border-faint'
const label = 'mb-1 block text-xs font-medium text-muted'

function ScheduleEditor({ value, onChange }: { value: Schedule; onChange: (s: Schedule) => void }) {
  const kinds: [Schedule['kind'], string][] = [
    ['daily', 'Каждый день'], ['weekly', 'По дням недели'], ['hours', 'Каждые N часов'],
    ['minutes', 'Каждые N минут'], ['once', 'Один раз'], ['cron', 'Свой cron'],
  ]
  const switchKind = (kind: Schedule['kind']) => {
    const time = 'time' in value ? value.time : '09:00'
    const defaults: Record<string, Schedule> = {
      daily: { kind: 'daily', time },
      weekly: { kind: 'weekly', time, days: [0, 1, 2, 3, 4] },
      hours: { kind: 'hours', every: 3, minute: 0 },
      minutes: { kind: 'minutes', every: 30 },
      once: { kind: 'once', at: new Date(Date.now() + 3600e3 - new Date().getTimezoneOffset() * 60e3).toISOString().slice(0, 16) },
      cron: { kind: 'cron', expr: '0 9 * * 1-5' },
    }
    onChange(defaults[kind])
  }
  return (
    <div className="space-y-2.5">
      <div className="flex flex-wrap gap-1.5">
        {kinds.map(([k, l]) => (
          <button
            key={k}
            onClick={() => switchKind(k)}
            className={`rounded-full border px-3 py-1 text-xs ${value.kind === k ? 'border-accent bg-accent/15 text-fg' : 'border-line text-muted hover:border-faint'}`}
          >
            {l}
          </button>
        ))}
      </div>
      {(value.kind === 'daily' || value.kind === 'weekly') && (
        <div className="flex flex-wrap items-center gap-3">
          <input type="time" className={`${input} w-32`} value={value.time} onChange={(e) => onChange({ ...value, time: e.target.value })} />
          {value.kind === 'weekly' && (
            <div className="flex gap-1">
              {DAYS.map((d, i) => {
                const on = value.days.includes(i)
                return (
                  <button
                    key={d}
                    onClick={() => onChange({ ...value, days: on ? value.days.filter((x) => x !== i) : [...value.days, i] })}
                    className={`h-8 w-9 rounded-md text-xs ${on ? 'bg-accent text-on-accent' : 'bg-surface2 text-muted'}`}
                  >
                    {d}
                  </button>
                )
              })}
            </div>
          )}
        </div>
      )}
      {value.kind === 'hours' && (
        <div className="flex items-center gap-2 text-sm text-muted">
          каждые
          <input type="number" min={1} max={23} className={`${input} w-20`} value={value.every} onChange={(e) => onChange({ ...value, every: +e.target.value })} />
          ч, в
          <input type="number" min={0} max={59} className={`${input} w-20`} value={value.minute} onChange={(e) => onChange({ ...value, minute: +e.target.value })} />
          мин
        </div>
      )}
      {value.kind === 'minutes' && (
        <div className="flex items-center gap-2 text-sm text-muted">
          каждые
          <input type="number" min={5} max={59} className={`${input} w-20`} value={value.every} onChange={(e) => onChange({ ...value, every: +e.target.value })} />
          мин
        </div>
      )}
      {value.kind === 'once' && (
        <input type="datetime-local" className={`${input} w-60`} value={value.at} onChange={(e) => onChange({ ...value, at: e.target.value })} />
      )}
      {value.kind === 'cron' && (
        <div>
          <input className={`${input} font-mono`} value={value.expr} onChange={(e) => onChange({ ...value, expr: e.target.value })} />
          <div className="mt-1 text-[11px] text-faint">минута час день месяц день_недели — например «0 9 * * 1-5»: по будням в 9:00</div>
        </div>
      )}
    </div>
  )
}

type Draft = Pick<Job, 'name' | 'prompt' | 'cwd' | 'schedule' | 'enabled' | 'mode' | 'model' | 'account'> & { id?: string; engine: Engine }

function JobEditor({ job, onClose }: { job: Draft; onClose: () => void }) {
  const projects = useStore((s) => s.projects)
  const meta = useStore((s) => s.meta)
  const accounts = useStore((s) => s.accounts)
  const [d, setD] = useState<Draft>(job)
  const [busy, setBusy] = useState(false)
  const engine = d.engine
  const codex = engine === 'codex'
  const up = (patch: Partial<Draft>) => setD({ ...d, ...patch })
  // у агентов разные режимы и модели: при смене агента сбрасываем то, чего у него нет
  const switchEngine = (next: Engine) => {
    if (next === engine) return
    const modes = next === 'codex' ? ['plan', 'acceptEdits', 'bypassPermissions'] : meta?.modes || Object.keys(MODES)
    setD({
      ...d, engine: next, account: null,
      mode: modes.includes(d.mode) ? d.mode : 'acceptEdits',
      model: next === 'codex' ? 'default' : meta?.default_model || 'default',
    })
  }

  const save = async () => {
    setBusy(true)
    try {
      if (codex) {
        const server = await api<{ engine?: string }>('/api/jobs?engine=codex')
        if (server.engine !== 'codex') throw new Error('Сервер WebApp обновляется. Дождитесь перезапуска и повторите сохранение.')
      }
      const { id, name, prompt, cwd, schedule, enabled, mode, model, account } = d
      const body = { name, prompt, cwd, schedule, enabled, mode, model, account: accounts.some((a) => a.id === account) ? account : null }
      if (id) await api(`/api/jobs/${id}?engine=${engine}`, { method: 'PATCH', json: body })
      else await api(`/api/jobs?engine=${engine}`, { method: 'POST', json: body })
      await loadJobs()
      onClose()
    } catch (e: any) {
      toast(e.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Window id="job-editor" title={d.id ? 'Изменить задание' : 'Новое задание'} size={{ w: 600, h: 720 }} min={{ w: 420, h: 360 }} onClose={onClose}>
        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-5 pt-4 pb-4">
          <div>
            <label className={label}>Агент</label>
            {d.id ? (
              <div className="text-sm">{AGENT[engine]} <span className="text-xs text-faint">· агент существующего задания не меняется</span></div>
            ) : (
              <div className="flex gap-1.5">
                {(['claude', 'codex'] as const).map((e) => (
                  <button
                    key={e}
                    onClick={() => switchEngine(e)}
                    className={`rounded-full border px-3 py-1 text-xs ${engine === e ? 'border-accent bg-accent/15 text-fg' : 'border-line text-muted hover:border-faint'}`}
                  >
                    {e === 'claude' ? 'Claude · Desktop' : 'Codex · WebApp'}
                  </button>
                ))}
              </div>
            )}
          </div>
          <div>
            <label className={label}>Название</label>
            <input className={input} placeholder="Например: утренняя сводка по логам" value={d.name} onChange={(e) => up({ name: e.target.value })} />
          </div>
          <div>
            <label className={label}>Проект</label>
            <Select
              className={input}
              title="Проект"
              placeholder="Выберите папку…"
              value={d.cwd}
              onChange={(cwd) => up({ cwd })}
              options={projects.map((p) => ({ value: p.path, label: p.root ? p.path : p.name, hint: p.root ? undefined : p.path }))}
            />
          </div>
          <div>
            <label className={label}>Что сделать</label>
            <textarea
              rows={5}
              className={`${input} resize-y leading-relaxed`}
              placeholder="Проверь логи за последние сутки, найди ошибки и кратко опиши, что случилось и что стоит исправить."
              value={d.prompt}
              onChange={(e) => up({ prompt: e.target.value })}
            />
          </div>
          <div>
            <label className={label}>Расписание</label>
            <ScheduleEditor value={d.schedule} onChange={(schedule) => up({ schedule })} />
            {codex && <div className="mt-2 text-[11px] text-faint">Время в часовом поясе ПК, на котором работает WebApp.</div>}
          </div>
          <div>
            <label className={label}>Аккаунт{!codex && ' для запуска из WebApp'}</label>
            <Select className={input} title="Аккаунт задания"
              value={accounts.some((a) => a.id === d.account) ? d.account! : 'default'}
              onChange={(id) => up({ account: id === 'default' ? null : id })}
              options={[{ value: 'default', label: 'По умолчанию' }, ...accounts.filter((a) => a.engine === engine)
                .map((a) => ({ value: a.id, label: a.name, hint: a.email ?? undefined }))]}
            />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className={label}>Разрешения</label>
              <Select
                className={input}
                title="Разрешения"
                value={d.mode}
                onChange={(mode) => up({ mode })}
                options={(codex ? ['plan', 'acceptEdits', 'bypassPermissions'] : meta?.modes || Object.keys(MODES)).map((m) => ({ value: m, label: MODES[m]?.label || m, hint: MODES[m]?.hint }))}
              />
            </div>
            <div>
              <label className={label}>Модель</label>
              <Select
                className={input}
                title="Модель"
                value={d.model || 'default'}
                onChange={(model) => up({ model })}
                options={((codex ? meta?.codex_models : meta?.models) || []).map((m) => ({ value: m.value, label: m.value === 'default' ? 'По умолчанию' : m.displayName }))}
              />
            </div>
          </div>
          {d.mode === 'default' && (
            <div className="rounded-lg border border-warn/30 bg-warn/5 px-3 py-2 text-xs text-warn">
              В режиме «Спрашивать разрешения» задание остановится на первом же действии и будет ждать вашего ответа в WebApp. Для заданий без присмотра обычно выбирают «Принимать правки».
            </div>
          )}
          {d.mode === 'bypassPermissions' && (
            <div className="rounded-lg border border-bad/30 bg-bad/5 px-3 py-2 text-xs text-bad">
              «Без подтверждений»: {codex ? 'Codex' : 'Claude'} сможет выполнять любые команды на ПК без вашего ведома. Используйте только для проверенных промптов.
            </div>
          )}
          <div className="flex items-start gap-2 rounded-lg bg-surface2/60 px-3 py-2 text-xs text-muted">
            <Monitor size={14} className="mt-0.5 shrink-0" />
            {codex
              ? 'Задание выполняется через Codex CLI. ПК и сервер WebApp должны работать; браузер можно закрыть. Изменения применяются сразу. С заданиями приложения Codex не синхронизируется.'
              : 'Задание сохраняется в Claude Desktop и выполняется им. Смена расписания, создание и включение применяются перезапуском Desktop (займёт ~20 с); правка только текста — сразу.'}
          </div>
        </div>
        <div className="safe-bottom flex shrink-0 justify-end gap-2 border-t border-line/60 px-5 py-3">
          <button className="rounded-lg px-4 py-2 text-sm text-muted hover:bg-surface2" onClick={onClose}>Отмена</button>
          <button
            disabled={busy || !d.prompt.trim() || !d.cwd}
            onClick={save}
            className="rounded-lg bg-accent px-4 py-2 text-sm font-medium text-on-accent hover:bg-accent-hi disabled:opacity-50"
          >
            {busy ? 'Сохранение…' : 'Сохранить'}
          </button>
        </div>
    </Window>
  )
}

function JobCard({ job, onEdit }: { job: Job; onEdit: () => void }) {
  const running = useStore((s) => s.running)
  const unread = useStore((s) => s.unread)
  const busy = job.runs.some((r) => r.sid && running.has(r.sid))
  const fresh = job.runs.some((r) => r.sid && unread.has(r.sid) && !running.has(r.sid))
  // история раскрыта, пока в ней есть что посмотреть: идущий запуск или непрочитанный ответ
  const [open, setOpen] = useState(busy || fresh)
  const engine = job.engine || 'claude'
  const url = `/api/jobs/${job.id}`
  const query = `?engine=${engine}`
  const act = (fn: () => Promise<unknown>) => fn().then(() => loadJobs()).catch((e) => toast(e.message))
  return (
    <div className={`rounded-xl border bg-surface ${job.enabled ? 'border-line' : 'border-line/50 opacity-70'}`}>
      <div className="flex items-start gap-3 p-4">
        <AlarmClock size={18} className={`mt-0.5 shrink-0 ${job.enabled ? 'text-accent' : 'text-faint'}`} />
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <span className="truncate font-medium">{job.name}</span>
            <span className="shrink-0 rounded-full border border-line px-1.5 py-px text-[10px] text-muted">{AGENT[engine]}</span>
            {busy && <span className="spin-star shrink-0 text-xs text-accent" title="Выполняется">✻</span>}
            {job.missing_file && <span title="Desktop не находит файл с промптом" className="text-xs text-bad">нет файла</span>}
          </div>
          <div className="mt-0.5 text-sm text-muted">{job.describe}</div>
          <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-faint">
            <span className="flex items-center gap-1"><FolderOpen size={11} /> {baseName(job.cwd)}</span>
            {job.enabled && job.next_run && <span>следующий: {when(job.next_run)}</span>}
            <LastRun at={job.last_run} />
            {job.enabled && job.retry && <span className="text-accent">Автоповтор {job.retry.attempt}: {when(job.retry.at)}</span>}
          </div>
        </div>
        <Toggle on={job.enabled} onChange={(enabled) => act(() => api(`${url}${query}`, { method: 'PATCH', json: { enabled } }))} />
      </div>
      <div className="flex items-center gap-1 border-t border-line/60 px-2 py-1.5">
        <button
          title="Выполнить сейчас на ПК (через WebApp)"
          onClick={() => act(async () => {
            const { sid } = await api<{ sid: string }>(`${url}/run${query}`, { method: 'POST' })
            select(sid)
          })}
          className="flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs text-fg hover:bg-surface2 disabled:opacity-40"
        >
          <Play size={13} className="text-accent" /> Запустить сейчас
        </button>
        <button onClick={onEdit} className="flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs text-muted hover:bg-surface2">
          <Pencil size={13} /> Изменить
        </button>
        <button
          onClick={() => confirm(`Удалить задание «${job.name}»?`) && act(() => api(`${url}${query}`, { method: 'DELETE' }))}
          className="flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs text-muted hover:bg-surface2 hover:text-bad"
        >
          <Trash2 size={13} />
        </button>
        {job.runs.length > 0 && (
          <button onClick={() => setOpen(!open)} className="ml-auto flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs text-muted hover:bg-surface2">
            {!open && fresh && <UnreadBadge label="Есть непрочитанные запуски" />}
            Запуски ({job.runs.length})
            <ChevronRight size={13} className={`transition-transform ${open ? 'rotate-90' : ''}`} />
          </button>
        )}
      </div>
      {open && (
        <div className="divide-y divide-line/50 border-t border-line/60">
          {job.runs.map((r, i) => (
            <button
              key={i}
              disabled={!r.sid}
              onClick={() => r.sid && select(r.sid)}
              className="block w-full px-4 py-2.5 text-left hover:bg-surface2/60 disabled:cursor-default disabled:hover:bg-transparent"
            >
              <div className="flex items-center gap-2 text-xs">
                <span className={r.sid && unread.has(r.sid) ? 'font-semibold text-fg' : 'text-faint'}>{when(r.at)}</span>
                {job.engine === 'codex' && <span className={r.status === 'error' ? 'text-bad' : 'text-muted'}>{({ running: 'Выполняется', ok: 'Процесс завершён', error: 'Ошибка процесса', interrupted: 'Прервано', started: 'Запускается' } as Record<string, string>)[r.status] || r.status}</span>}
                {job.engine !== 'codex' && r.sid && running.has(r.sid) && <span className="text-muted">Выполняется</span>}
                {r.sid && running.has(r.sid) && <span className="spin-star text-accent">✻</span>}
                {r.sid && !running.has(r.sid) && unread.has(r.sid) && <UnreadBadge />}
              </div>
              {job.engine === 'codex' && <div className="mt-1 text-xs text-muted">Результат задания: {({ completed: 'Выполнено', partial: 'Частично выполнено', blocked: 'Заблокировано', error: 'Ошибка', unreported: 'Не подтверждён' } as Record<string, string>)[r.task_status || 'unreported']}{r.task_result?.summary && ` · ${r.task_result.summary}`}</div>}
              {r.browser_wait && <div className="mt-1 text-xs text-accent">Ожидает браузер · место {r.browser_wait.position}{r.browser_wait.reason === 'manual' ? ' · управление пользователя' : r.browser_wait.reason === 'windows_full' ? ' · все окна браузера заняты' : ''}</div>}
              {!!r.retry_attempt && <div className="mt-1 text-xs text-muted">Повтор после временного сбоя · попытка {r.retry_attempt}</div>}
              {r.retry_state === 'pending' && <div className="mt-1 text-xs text-accent">Автоповтор: {when(r.retry_at || null)}</div>}
              {r.retry_state === 'exhausted' && <div className="mt-1 text-xs text-warn">Лимит автоповторов исчерпан</div>}
              {r.retry_state === 'expired' && <div className="mt-1 text-xs text-muted">Время восстановления за этот день истекло</div>}
              {r.title && r.title !== job.name && <div className="mt-1 line-clamp-2 text-xs text-muted">{r.title}</div>}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

export function Jobs() {
  const current = useStore((s) => s.engine)
  const all = useStore((s) => s.jobs)
  const meta = useStore((s) => s.meta)
  // фильтр не запоминаем: страница всегда открывается со всеми заданиями обоих агентов
  const [filter, setFilter] = useState<Filter>('all')
  const jobs = filter === 'all' ? all : all.filter((j) => (j.engine || 'claude') === filter)
  const count = (e: Engine) => all.filter((j) => (j.engine || 'claude') === e).length
  const showClaude = filter !== 'codex'
  const showCodex = filter === 'codex' || (filter === 'all' && count('codex') > 0)
  const [edit, setEdit] = useState<Draft | null>(null)
  const newEngine: Engine = filter === 'all' ? current : filter
  const blank: Draft = {
    engine: newEngine, name: '', prompt: '', cwd: '', schedule: { kind: 'daily', time: '09:00' }, enabled: true,
    mode: 'acceptEdits', model: newEngine === 'codex' ? 'default' : meta?.default_model || 'default',
  }
  const filters: [Filter, string, number][] = [['all', 'Все', all.length], ['claude', 'Claude', count('claude')], ['codex', 'Codex', count('codex')]]
  return (
    <div className="flex h-full min-w-0 flex-1 flex-col">
      <header className="pt-safe flex h-12 shrink-0 items-center gap-2 border-b border-line/60 px-2 md:px-4">
        <button className="rounded-md p-1.5 text-muted hover:bg-surface2 md:hidden" onClick={() => toggleSidebar(true)}>
          <Menu size={19} />
        </button>
        <AlarmClock size={16} className="text-accent" />
        <div className="min-w-0 flex-1">
          <div className="text-[14px] font-medium">Задания по расписанию</div>
          <div className="truncate text-[11px] text-faint">Claude — через Claude Desktop · Codex — сервером WebApp на ПК</div>
        </div>
        <button onClick={() => setEdit(blank)} className="flex items-center gap-1.5 rounded-lg bg-accent px-3 py-1.5 text-sm font-medium text-on-accent hover:bg-accent-hi">
          <Plus size={15} /> Новое
        </button>
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto layout-content space-y-3 px-4 py-6 max-md:pb-[calc(1.5rem+var(--sab))] md:px-6">
          <div className="flex flex-wrap gap-1.5" role="tablist" aria-label="Агент">
            {filters.map(([f, l, n]) => (
              <button
                key={f}
                role="tab"
                aria-selected={filter === f}
                onClick={() => setFilter(f)}
                className={`rounded-full border px-3 py-1 text-xs ${filter === f ? 'border-accent bg-accent/15 text-fg' : 'border-line text-muted hover:border-faint'}`}
              >
                {l} <span className="text-faint">{n}</span>
              </button>
            ))}
          </div>
          {showClaude && <SyncBanner />}
          {showCodex && <div className="rounded-xl border border-line bg-surface px-3.5 py-2.5 text-xs text-muted">Задания Codex выполняет сервер WebApp: для запусков по расписанию оставьте ПК и сервер включёнными. Время — по часовому поясу ПК. После перерыва пропущенное задание запустится один раз.</div>}
          {jobs.length === 0 ? (
            <div className="flex flex-col items-center py-16 text-center">
              <AlarmClock size={40} className="mb-3 text-accent" />
              <div className="text-lg font-medium">Пока нет заданий</div>
              <div className="mt-1 max-w-sm text-sm text-muted">
                {filter === 'codex' ? 'Создайте задание для Codex: выберите проект, промпт и расписание. ' : filter === 'claude' ? 'Это задания Claude Desktop: всё, что создано здесь, появится в Desktop, и наоборот. ' : 'Здесь собраны задания Claude Desktop и Codex. '}
                Например: «каждое утро проверь логи сервера и пришли сводку».
              </div>
              <button onClick={() => setEdit(blank)} className="mt-5 flex items-center gap-2 rounded-xl bg-accent px-5 py-2.5 font-medium text-on-accent hover:bg-accent-hi">
                <Plus size={17} /> Создать задание
              </button>
            </div>
          ) : (
            jobs.map((j) => <JobCard key={`${j.engine || 'claude'}:${j.id}`} job={j} onEdit={() => setEdit({ ...j, engine: j.engine || 'claude' })} />)
          )}
        </div>
      </div>
      {edit && <JobEditor job={edit} onClose={() => setEdit(null)} />}
    </div>
  )
}
