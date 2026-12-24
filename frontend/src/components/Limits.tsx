import { Gauge, Loader2, RotateCcw } from '../lib/icons'
import { useEffect, useRef, useState } from 'react'
import { Dropdown } from './Dropdown'
import { setLimitResets, toast, useSessionAccountId, useStore } from '../store'
import { api } from '../api'
import { plural } from '../lib/format'
import type { AccountInfo, Engine } from '../types'

export type Limits = {
  windows: Record<string, { utilization: number | null; resetsAt: number | null; status?: string; name?: string }>
  updated: number
  overage?: string | null
  account?: string | null
}

/** Неиспользованный сброс лимитов подписки Claude — то же, что команда /limit-reset в Claude Code. */
export type LimitReset = {
  id: string
  type: 'session' | 'weekly' | 'fable' | 'full'
  label: string
  left: number
  total: number
  startsAt: number | null
  endsAt: number | null
  usableNow: boolean
  requiresLimit: boolean
  unavailable: string | null
}
export type LimitResets = { available: number; grants: LimitReset[]; cooldownUntil: number | null; updated: number }

const NAMES: Record<string, string> = {
  five_hour: '5 часов',
  seven_day: 'Неделя',
  seven_day_opus: 'Неделя · Opus',
  seven_day_sonnet: 'Неделя · Sonnet',
}
const ORDER = ['five_hour', 'seven_day', 'seven_day_opus', 'seven_day_sonnet', 'primary', 'secondary']

function color(p: number) {
  return p >= 90 ? 'bg-bad' : p >= 70 ? 'bg-warn' : 'bg-ok'
}
function textColor(p: number) {
  return p >= 90 ? 'text-bad' : p >= 70 ? 'text-warn' : 'text-muted'
}

function resetIn(ts: number, now: number): string {
  const s = ts - now / 1000
  if (s < 3600) return `через ${Math.ceil(s / 60)} мин`
  if (s < 86400) return `через ${Math.floor(s / 3600)} ч ${Math.floor((s % 3600) / 60)} мин`
  const d = new Date(ts * 1000)
  return d.toLocaleString('ru-RU', { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
}

type LimitRow = { key: string; name: string; pct: number; resetsAt: number | null }

export function useLimitRows(limits: Limits | null) {
  const [now, setNow] = useState(Date.now)
  useEffect(() => {
    if (!limits) return
    let timer: number
    const tick = () => {
      window.clearTimeout(timer)
      const current = Date.now()
      let delay = 30_000
      for (const { resetsAt } of Object.values(limits.windows)) {
        const remaining = (resetsAt ?? 0) * 1000 - current
        if (remaining > 0) delay = Math.min(delay, remaining)
      }
      setNow(current)
      timer = window.setTimeout(tick, Math.ceil(delay))
    }
    tick()
    document.addEventListener('visibilitychange', tick)
    return () => {
      window.clearTimeout(timer)
      document.removeEventListener('visibilitychange', tick)
    }
  }, [limits])

  const list: LimitRow[] = []
  if (limits) {
    const keys = [...ORDER, ...Object.keys(limits.windows).filter((key) => !ORDER.includes(key))]
    for (const key of keys) {
      const usage = limits.windows[key]
      if (usage?.utilization == null) continue
      const resetsAt = usage.resetsAt || null
      const expired = resetsAt != null && resetsAt * 1000 <= now
      list.push({
        key, name: usage.name || NAMES[key] || key,
        pct: expired ? 0 : Math.round(usage.utilization * 100),
        resetsAt: expired ? null : resetsAt,
      })
    }
  }
  return { list, now }
}

function fiveHourLimit(list: LimitRow[]) {
  return list.find((r) => r.key === 'five_hour' || (['primary', 'secondary'].includes(r.key) && r.name === '5 ч'))
}

const RESET_LABELS: Record<LimitReset['type'], string> = {
  full: 'Сбросить лимиты',
  session: 'Сбросить 5 часов',
  weekly: 'Сбросить неделю',
  fable: 'Сбросить Fable',
}

function shortDate(ts: number) {
  return new Date(ts * 1000).toLocaleString('ru-RU', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
}

/** Сбросы, которые ещё можно использовать: сервер отвечает раз в несколько минут, срок проверяем по часам. */
function activeResets(resets: LimitResets | null | undefined, now: number) {
  const grants = resets?.grants.filter((g) => g.left > 0 && (!g.endsAt || g.endsAt * 1000 > now)) ?? []
  return { grants, available: grants.reduce((n, g) => n + g.left, 0) }
}

function resetsTitle(available: number) {
  return `Доступно ${available} ${plural(available, 'сброс', 'сброса', 'сбросов')} лимитов`
}

function resetNote(g: LimitReset, now: number): string | null {
  if (g.startsAt && g.startsAt * 1000 > now) return `с ${shortDate(g.startsAt)}`
  if (g.usableNow) return null
  return g.requiresLimit ? 'когда упрётесь в лимит' : 'сейчас недоступен'
}

/** Кнопка сброса. Сброс не вернуть, поэтому первое нажатие только переспрашивает, а двойной клик не считается ответом. */
function ResetButton({ grant, account, now }: { grant: LimitReset; account: string | null; now: number }) {
  const [asked, setAsked] = useState<number | null>(null)
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    if (asked == null || busy) return
    const timer = setTimeout(() => setAsked(null), 5000)
    return () => clearTimeout(timer)
  }, [asked, busy])
  const click = async () => {
    if (asked == null) return setAsked(performance.now())
    if (performance.now() - asked < 500) return
    setBusy(true)
    try {
      const { message } = await api<{ message: string }>('/api/limits/claude/resets', { method: 'POST', json: { account, grant: grant.id } })
      toast(message)
    } catch (e) {
      toast((e as Error).message)
    } finally {
      setBusy(false)
      setAsked(null)
    }
  }
  const note = resetNote(grant, now)
  const Icon = busy ? Loader2 : RotateCcw
  return (
    <button type="button" disabled={busy || !!note} onClick={click}
      title={[grant.endsAt && `до ${shortDate(grant.endsAt)}`, note].filter(Boolean).join(' · ') || undefined}
      className={`flex w-full items-center justify-center gap-1.5 rounded-full border px-3 py-2 text-xs font-medium disabled:opacity-50 md:py-1.5 ${asked == null
        ? 'border-line text-fg enabled:hover:bg-surface2' : 'border-transparent bg-accent text-on-accent hover:bg-accent-hi'}`}>
      <Icon size={12} className={busy ? 'animate-spin' : ''} />
      {asked == null ? `${RESET_LABELS[grant.type]}${grant.left > 1 ? ` · ${grant.left}` : ''}` : 'Точно сбросить?'}
    </button>
  )
}

/** Подробно: полоски по каждому окну, время сброса и кнопки доступных сбросов. */
function LimitsDetails({ list, now, resets, account }: {
  list: LimitRow[]; now: number; resets: LimitResets | null; account: string | null
}) {
  return (
    <div className="space-y-2.5">
      {list.map((r) => (
        <div key={r.key}>
          <div className="mb-1 flex items-baseline justify-between gap-2 text-xs">
            <span className="min-w-0 break-words font-medium text-fg">{r.name}</span>
            <span className={`shrink-0 tabular-nums ${textColor(r.pct)}`}>{r.pct}% · осталось {Math.max(0, 100 - r.pct)}%</span>
          </div>
          <div className="h-1.5 overflow-hidden rounded-full bg-surface2">
            <div className={`h-full rounded-full ${color(r.pct)}`} style={{ width: `${Math.min(100, r.pct)}%` }} />
          </div>
          {r.resetsAt && <div className="mt-0.5 text-[11px] text-faint">сброс {resetIn(r.resetsAt, now)}</div>}
        </div>
      ))}
      {activeResets(resets, now).grants.map((g) => <ResetButton key={g.id} grant={g} account={account} now={now} />)}
    </div>
  )
}

function strokeColor(p: number) {
  return p >= 90 ? 'stroke-bad' : p >= 70 ? 'stroke-warn' : 'stroke-ok'
}

/** Кольцо-индикатор: заполнение = процент использования. */
function Ring({ pct, size = 18 }: { pct: number; size?: number }) {
  const r = (size - 3) / 2
  const len = 2 * Math.PI * r
  const fill = (Math.min(100, Math.max(0, pct)) / 100) * len
  return (
    <svg aria-hidden="true" width={size} height={size} viewBox={`0 0 ${size} ${size}`} className="-rotate-90 shrink-0">
      <circle cx={size / 2} cy={size / 2} r={r} fill="none" strokeWidth={2.5} className="stroke-surface2" />
      {fill > 0 && <circle
        cx={size / 2}
        cy={size / 2}
        r={r}
        fill="none"
        strokeWidth={2.5}
        strokeLinecap="round"
        strokeDasharray={`${fill} ${len}`}
        className={strokeColor(pct)}
      />}
    </svg>
  )
}

/** Компактно для поля ввода: кольцо по 5-часовому окну, по нажатию — подробности. */
export function LimitsBadge({ engine, sid }: { engine: Engine; sid: string }) {
  const account = useSessionAccountId(sid, engine)
  return <AccountLimitsBadge key={`${engine}:${account}`} engine={engine} account={account} />
}

/** Лимиты подписки аккаунта: Claude — из ответов CLI, Codex — запросом раз в минуту. */
export function useAccountLimits(engine: Engine | null, account: string | null): Limits | null {
  const claudeLimits = useStore((s) => engine === 'claude' ? s.limits[account ?? 'c_system'] as Limits | undefined : undefined)
  const revision = useStore((s) => engine === 'codex' ? s.codexLimitRevision[account ?? 'x_system'] : undefined)
  const [codexLimits, setCodexLimits] = useState<Limits | null>(null)
  useEffect(() => {
    if (engine !== 'codex') return
    let active = true
    const refresh = async () => {
      try {
        const result = await api<{ limits: Limits | null }>(`/api/limits/codex${account ? `?account=${encodeURIComponent(account)}` : ''}`)
        if (active) setCodexLimits(result.limits)
      } catch {
        if (active) setCodexLimits(null)
      }
    }
    refresh()
    const timer = setInterval(refresh, 60_000)
    return () => { active = false; clearInterval(timer) }
  }, [engine, account, revision])
  return (engine === 'codex' ? codexLimits : claudeLimits) ?? null
}

/** Сбросы лимитов аккаунта Claude. Сервер спрашивает Anthropic не чаще раза в 5 минут на аккаунт. */
export function useLimitResets(engine: Engine | null, account: string | null): LimitResets | null {
  const key = account ?? 'c_system'
  const resets = useStore((s) => engine === 'claude' ? s.limitResets[key] as LimitResets | null | undefined : null)
  useEffect(() => {
    if (engine !== 'claude') return
    let active = true
    const refresh = async () => {
      try {
        const result = await api<{ resets: LimitResets | null }>(`/api/limits/claude/resets${account ? `?account=${encodeURIComponent(account)}` : ''}`)
        if (active) setLimitResets(key, result.resets)
      } catch {
        // подсказка необязательная: при сбое сети оставляем то, что уже показали
      }
    }
    refresh()
    const timer = setInterval(refresh, 300_000)
    return () => { active = false; clearInterval(timer) }
  }, [engine, account, key])
  return resets ?? null
}

/** Значок «есть сбросы лимитов» рядом с процентом. */
function ResetsMark({ available }: { available: number }) {
  if (!available) return null
  return (
    <span className="flex items-center gap-0.5 text-[11px] tabular-nums text-accent">
      <RotateCcw size={10} aria-hidden="true" />{available}
    </span>
  )
}

export function AccountUsage({ account, compact }: { account: AccountInfo; compact?: boolean }) {
  const engine = account.status === 'ok' && account.engine !== 'api' ? account.engine : null
  const limits = useAccountLimits(engine, account.id)
  const resets = useLimitResets(engine, account.id)
  const { list, now } = useLimitRows(limits)
  const { available } = activeResets(resets, now)
  if (compact) {
    const usage = fiveHourLimit(list)
    const usageTitle = usage ? `5-часовой лимит, использовано ${usage.pct}%` : 'Данных о 5-часовом лимите пока нет'
    return (
      <span className={`flex shrink-0 items-center gap-1 whitespace-nowrap text-[11px] tabular-nums ${usage ? textColor(usage.pct) : 'text-faint'}`}
        title={available ? `${usageTitle} · ${resetsTitle(available)}` : usageTitle}>
        {usage && <Ring pct={usage.pct} size={14} />}
        <span>5 ч · {usage ? `${usage.pct}%` : '—'}</span>
        <ResetsMark available={available} />
      </span>
    )
  }
  return (
    <div className="mt-3 border-t border-line/60 pt-3">
      {engine && ((limits && list.length > 0) || available > 0)
        ? <LimitsDetails list={list} now={now} resets={resets} account={account.id} />
        : <p className="text-[11px] text-faint">Данных о лимитах пока нет</p>}
    </div>
  )
}

function AccountLimitsBadge({ engine, account }: { engine: Engine; account: string | null }) {
  const limits = useAccountLimits(engine, account)
  const resets = useLimitResets(engine, account)
  const { list, now } = useLimitRows(limits)
  const { available } = activeResets(resets, now)
  const [open, setOpen] = useState(false)
  const btn = useRef<HTMLButtonElement>(null)
  const accountLabel = useStore((s) => {
    const item = s.accounts.find((a) => a.id === account)
    return item ? item.email || item.name : null
  })
  if (!limits || !list.length) return null
  // в кольце — 5-часовое окно; если его нет в данных — то, что есть
  const top = fiveHourLimit(list) || list[0]
  const label = [...list.map((r) => `${r.name}: ${r.pct}%`), ...(available ? [resetsTitle(available)] : [])].join(' · ')
  const accountName = accountLabel || limits.account
  const provider = engine === 'codex' ? 'Codex' : 'Claude'
  return (
    <div className="shrink-0">
      <button
        ref={btn}
        onClick={() => setOpen(!open)}
        title={`Лимиты подписки ${provider} — ${label}`}
        className={`flex h-11 items-center gap-1 rounded-lg px-1.5 max-md:min-w-9 max-md:justify-center md:h-7 md:rounded-md hover:bg-surface2 ${open ? 'bg-surface2' : ''}`}
      >
        <Ring pct={top.pct} />
        <span className={`hidden text-[11px] tabular-nums md:inline ${textColor(top.pct)}`}>{top.pct}%</span>
        <ResetsMark available={available} />
      </button>
      {open && (
        <Dropdown anchor={btn} onClose={() => setOpen(false)} side="top" align="end" width={272}>
          <div className="px-4 pt-1 pb-3 md:px-3 md:pt-2">
            <div className="mb-2 flex min-w-0 items-center gap-1.5 text-sm font-medium"><Gauge size={14} className="shrink-0 text-accent" /> Лимиты {provider}</div>
            {accountName && <div className="mb-2 truncate text-xs text-faint" title={accountName}>{accountName}</div>}
            <LimitsDetails list={list} now={now} resets={resets} account={account} />
          </div>
        </Dropdown>
      )}
    </div>
  )
}
