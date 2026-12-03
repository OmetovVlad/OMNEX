import { Gauge } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Dropdown } from './Dropdown'
import { useSessionAccountId, useStore } from '../store'
import { api } from '../api'
import type { Engine } from '../types'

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

function resetIn(ts: number | null, now: number): string {
  if (!ts) return ''
  const s = Math.max(0, ts - now / 1000)
  if (s < 3600) return `через ${Math.ceil(s / 60)} мин`
  if (s < 86400) return `через ${Math.floor(s / 3600)} ч ${Math.floor((s % 3600) / 60)} мин`
  const d = new Date(ts * 1000)
  return d.toLocaleString('ru-RU', { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
}

function useNow() {
  const [now, setNow] = useState(Date.now())
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 30_000)
    return () => clearInterval(t)
  }, [])
  return now
}

export function rows(l: Limits) {
  return ORDER.filter((k) => l.windows[k]?.utilization != null).map((k) => {
    const w = l.windows[k]
    return { key: k, name: w.name || NAMES[k] || k, pct: Math.round((w.utilization || 0) * 100), resetsAt: w.resetsAt }
  })
}

/** Подробно: полоски по каждому окну и время сброса. */
export function LimitsDetails({ limits, engine }: { limits: Limits; engine: Engine }) {
  const now = useNow()
  const ago = Math.round((now / 1000 - limits.updated) / 60)
  return (
    <div className="space-y-2.5">
      {rows(limits).map((r) => (
        <div key={r.key}>
          <div className="mb-1 flex items-baseline justify-between text-xs">
            <span className="font-medium text-fg">{r.name}</span>
            <span className={textColor(r.pct)}>{r.pct}% · осталось {Math.max(0, 100 - r.pct)}%</span>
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
    <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} className="-rotate-90 shrink-0">
      <circle cx={size / 2} cy={size / 2} r={r} fill="none" strokeWidth={2.5} className="stroke-surface2" />
      <circle
        cx={size / 2}
        cy={size / 2}
        r={r}
        fill="none"
        strokeWidth={2.5}
        strokeLinecap="round"
        strokeDasharray={`${fill} ${len}`}
        className={strokeColor(pct)}
      />
    </svg>
  )
}

/** Компактно для поля ввода: кольцо по 5-часовому окну, по нажатию — подробности. */
export function LimitsBadge({ engine, sid }: { engine: Engine; sid: string }) {
  const account = useSessionAccountId(sid, engine)
  return <AccountLimitsBadge key={`${engine}:${account}`} engine={engine} account={account} />
}

/** Лимиты подписки аккаунта: Claude — из ответов CLI, Codex — запросом раз в минуту. */
export function useAccountLimits(engine: Engine, account: string | null): Limits | null {
  const claudeLimits = useStore((s) => s.limits[account ?? 'c_system']) as Limits | undefined
  const revision = useStore((s) => s.codexLimitRevision[account ?? 'x_system'])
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

function AccountLimitsBadge({ engine, account }: { engine: Engine; account: string | null }) {
  const limits = useAccountLimits(engine, account)
  const [open, setOpen] = useState(false)
  const btn = useRef<HTMLButtonElement>(null)
  const accountLabel = useStore((s) => {
    const item = s.accounts.find((a) => a.id === account)
    return item ? item.email || item.name : null
  })
  if (!limits) return null
  const list = rows(limits).filter((r) => ['five_hour', 'seven_day', 'primary', 'secondary'].includes(r.key))
  if (!list.length) return null
  // в кольце — 5-часовое окно; если его нет в данных — то, что есть
  const top = list.find((r) => r.key === 'five_hour') || list[0]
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
            <LimitsDetails limits={limits} engine={engine} />
          </div>
        </Dropdown>
      )}
    </div>
  )
}
