import { Gauge } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Dropdown } from './Dropdown'
import { useSessionAccountId, useStore } from '../store'
import { api } from '../api'
import type { AccountInfo, Engine } from '../types'

export type Limits = {
  windows: Record<string, { utilization: number | null; resetsAt: number | null; status?: string; name?: string }>
  updated: number
  overage?: string | null
  account?: string | null
}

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

/** Подробно: полоски по каждому окну и время сброса. */
function LimitsDetails({ list, updated, engine, now }: { list: LimitRow[]; updated: number; engine: Engine; now: number }) {
  const ago = Math.round((now / 1000 - updated) / 60)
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
      <div className="text-[11px] text-faint">
        обновлено {ago < 1 ? 'только что' : `${ago} мин назад`} · {engine === 'codex' ? 'данные аккаунта Codex' : 'цифры приходят с каждым ответом Claude'}
      </div>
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

export function AccountUsage({ account, compact }: { account: AccountInfo; compact?: boolean }) {
  const engine = account.status === 'ok' && account.engine !== 'api' ? account.engine : null
  const limits = useAccountLimits(engine, account.id)
  const { list, now } = useLimitRows(limits)
  if (compact) {
    const usage = fiveHourLimit(list)
    return (
      <span className={`flex shrink-0 items-center gap-1 whitespace-nowrap text-[11px] tabular-nums ${usage ? textColor(usage.pct) : 'text-faint'}`}
        title={usage ? `5-часовой лимит, использовано ${usage.pct}%` : 'Данных о 5-часовом лимите пока нет'}>
        {usage && <Ring pct={usage.pct} size={14} />}
        5 ч · {usage ? `${usage.pct}%` : '—'}
      </span>
    )
  }
  return (
    <div className="mt-3 border-t border-line/60 pt-3">
      {engine && limits && list.length > 0
        ? <LimitsDetails list={list} updated={limits.updated} engine={engine} now={now} />
        : <p className="text-[11px] text-faint">Данных о лимитах пока нет</p>}
    </div>
  )
}

function AccountLimitsBadge({ engine, account }: { engine: Engine; account: string | null }) {
  const limits = useAccountLimits(engine, account)
  const { list, now } = useLimitRows(limits)
  const [open, setOpen] = useState(false)
  const btn = useRef<HTMLButtonElement>(null)
  const accountLabel = useStore((s) => {
    const item = s.accounts.find((a) => a.id === account)
    return item ? item.email || item.name : null
  })
  if (!limits || !list.length) return null
  // в кольце — 5-часовое окно; если его нет в данных — то, что есть
  const top = fiveHourLimit(list) || list[0]
  const label = list.map((r) => `${r.name}: ${r.pct}%`).join(' · ')
  const accountName = accountLabel || limits.account
  const provider = engine === 'codex' ? 'Codex' : 'Claude'
  return (
    <div className="shrink-0">
      <button
        ref={btn}
        onClick={() => setOpen(!open)}
        title={`Лимиты подписки ${provider} — ${label}`}
        className={`flex h-9 items-center gap-1 rounded-lg px-1.5 md:h-7 md:rounded-md hover:bg-surface2 ${open ? 'bg-surface2' : ''}`}
      >
        <Ring pct={top.pct} />
        <span className={`hidden text-[11px] tabular-nums md:inline ${textColor(top.pct)}`}>{top.pct}%</span>
      </button>
      {open && (
        <Dropdown anchor={btn} onClose={() => setOpen(false)} side="top" align="end" width={272}>
          <div className="px-4 pt-1 pb-3 md:px-3 md:pt-2">
            <div className="mb-2 flex min-w-0 items-center gap-1.5 text-sm font-medium"><Gauge size={14} className="shrink-0 text-accent" /> Лимиты {provider}</div>
            {accountName && <div className="mb-2 truncate text-xs text-faint" title={accountName}>{accountName}</div>}
            <LimitsDetails list={list} updated={limits.updated} engine={engine} now={now} />
          </div>
        </Dropdown>
      )}
    </div>
  )
}
