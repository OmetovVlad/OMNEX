import { Archive, Cloud, GitBranch, Pencil, Tag } from '../../lib/icons'
import { memo, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { authorColor, buildGraph, GRAPH_COLORS, initials, parseRefs, type GraphRow, type RefBadge } from '../../lib/git-graph'
import type { GitCommit } from '../../lib/git'
import { spinner } from './GitUi'

export const ROW = 26
const LANE = 14
const MAX_LANES = 24
const BADGES = 3 // остальные подписи — в «+N» с подсказкой

export function formatDate(seconds: number, full = false, short = false) {
  const d = new Date(seconds * 1000)
  if (short) {
    const sameDay = d.toDateString() === new Date().toDateString()
    return sameDay ? d.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' }) : d.toLocaleDateString('ru-RU', { day: 'numeric', month: 'short', year: d.getFullYear() === new Date().getFullYear() ? undefined : '2-digit' })
  }
  if (full) return d.toLocaleString('ru-RU', { day: 'numeric', month: 'long', year: 'numeric', hour: '2-digit', minute: '2-digit' })
  const now = new Date()
  const time = d.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' })
  if (d.toDateString() === now.toDateString()) return `сегодня, ${time}`
  const yesterday = new Date(now.getTime() - 86400000)
  if (d.toDateString() === yesterday.toDateString()) return `вчера, ${time}`
  return d.toLocaleDateString('ru-RU', d.getFullYear() === now.getFullYear() ? { day: 'numeric', month: 'short' } : { day: 'numeric', month: 'short', year: 'numeric' }) + `, ${time}`
}

export function Avatar({ name, email, size = 18 }: { name: string; email: string; size?: number }) {
  return <span aria-hidden="true" className="inline-flex shrink-0 items-center justify-center rounded-full font-sans font-semibold text-white"
    style={{ width: size, height: size, fontSize: size * 0.42, background: authorColor(email || name) }}>{initials(name)}</span>
}

export function RefPill({ badge, onMenu, onClick }: { badge: RefBadge; onMenu?: (e: React.MouseEvent, b: RefBadge) => void; onClick?: (b: RefBadge) => void }) {
  const tone = badge.kind === 'tag' ? 'is-tag' : badge.kind === 'remote' ? 'is-remote' : badge.kind === 'head' ? 'is-head' : badge.current ? 'is-current' : 'is-local'
  return <span title={badge.kind === 'tag' ? `Тег ${badge.name}` : badge.kind === 'remote' ? `Удалённая ветка ${badge.name}` : badge.kind === 'head' ? 'HEAD отсоединён' : `${badge.current ? 'Текущая ветка' : 'Ветка'} ${badge.name}${badge.synced ? ' (совпадает с удалённой)' : ''}`}
    onContextMenu={onMenu ? (e) => { e.preventDefault(); e.stopPropagation(); onMenu(e, badge) } : undefined}
    onDoubleClick={onClick ? (e) => { e.stopPropagation(); onClick(badge) } : undefined}
    className={`git-ref ${tone}`}>
    {badge.kind === 'tag' ? <Tag size={10} /> : badge.kind === 'remote' ? <Cloud size={10} /> : <GitBranch size={10} />}
    <span className="truncate">{badge.name}</span>
    {badge.synced && <Cloud size={10} className="opacity-70" />}
  </span>
}

function Lanes({ row, width, head }: { row: GraphRow; width: number; head: boolean }) {
  const x = (i: number) => i * LANE + LANE / 2 + 4
  const y = (v: number) => v * ROW
  const color = (c: number) => GRAPH_COLORS[c % GRAPH_COLORS.length]
  return <svg width={width} height={ROW} className="shrink-0 overflow-visible" aria-hidden="true">
    {row.segments.map((s, i) => {
      if (s.x1 >= MAX_LANES && s.x2 >= MAX_LANES) return null
      const x1 = x(Math.min(s.x1, MAX_LANES)), x2 = x(Math.min(s.x2, MAX_LANES)), y1 = y(s.y1), y2 = y(s.y2)
      if (x1 === x2) return <line key={i} x1={x1} y1={y1} x2={x2} y2={y2} stroke={color(s.color)} strokeWidth={2} />
      const my = (y1 + y2) / 2
      return <path key={i} d={`M ${x1} ${y1} C ${x1} ${my} ${x2} ${my} ${x2} ${y2}`} fill="none" stroke={color(s.color)} strokeWidth={2} />
    })}
    {head && <circle cx={x(row.col)} cy={ROW / 2} r={7} fill="none" stroke={color(row.color)} strokeWidth={1.5} opacity={0.6} />}
    {row.merge
      ? <circle cx={x(row.col)} cy={ROW / 2} r={4} fill="var(--color-bg)" stroke={color(row.color)} strokeWidth={2} />
      : <circle cx={x(row.col)} cy={ROW / 2} r={4.5} fill={color(row.color)} />}
  </svg>
}

type Props = {
  commits: GitCommit[]
  graph: boolean
  selected: string | null
  head: string | null
  changes: number
  changesSelected: boolean
  more: boolean
  loading: boolean
  loadingMore: boolean
  remotes: string[]
  upstreams: Record<string, string | null>
  compact: boolean
  empty: ReactNode
  focusKey: number
  onSelect: (hash: string) => void
  onSelectChanges: () => void
  onMenu: (e: React.MouseEvent, commit: GitCommit) => void
  onRefMenu: (e: React.MouseEvent, badge: RefBadge) => void
  onRefOpen: (badge: RefBadge) => void
  onOpen: (commit: GitCommit) => void
  onMore: () => void
  compare?: string | null // второй выбранный коммит (Ctrl+щелчок) — сравнение
  onCompare?: (hash: string) => void
}

export const CommitList = memo(function CommitList(p: Props) {
  const box = useRef<HTMLDivElement>(null)
  const [scroll, setScroll] = useState(0)
  const [height, setHeight] = useState(400)
  const rows = useMemo(() => (p.graph ? buildGraph(p.commits) : null), [p.commits, p.graph])
  const lanes = useMemo(() => Math.min(MAX_LANES, rows ? rows.reduce((m, r) => Math.max(m, r.width), 1) : 0), [rows])
  const graphWidth = rows ? lanes * LANE + 10 : 0
  const pseudo = p.changes > 0 && p.graph ? 1 : 0
  const total = p.commits.length + pseudo
  const index = p.changesSelected ? 0 : p.commits.findIndex((c) => c.hash === p.selected) + pseudo

  useLayoutEffect(() => {
    const el = box.current
    if (!el) return
    const ro = new ResizeObserver(() => setHeight(el.clientHeight))
    ro.observe(el)
    setHeight(el.clientHeight)
    return () => ro.disconnect()
  }, [])
  // Выбранная строка всегда в зоне видимости (переход к ветке, клавиши)
  useEffect(() => {
    const el = box.current
    if (!el || index < 0) return
    const top = index * ROW + ROW, bottom = top + ROW
    if (top < el.scrollTop + ROW) el.scrollTop = top - ROW * 2
    else if (bottom > el.scrollTop + el.clientHeight) el.scrollTop = bottom - el.clientHeight + ROW
  }, [index, p.focusKey])
  useEffect(() => {
    if (p.more && !p.loadingMore && scroll + height > total * ROW - ROW * 30) p.onMore()
  }, [scroll, height, total, p])

  const first = Math.max(0, Math.floor(scroll / ROW) - 10)
  const last = Math.min(total, Math.ceil((scroll + height) / ROW) + 10)
  const move = (delta: number) => {
    const next = Math.max(0, Math.min(total - 1, (index < 0 ? -1 : index) + delta))
    if (pseudo && next === 0) p.onSelectChanges()
    else if (p.commits[next - pseudo]) p.onSelect(p.commits[next - pseudo].hash)
  }
  const onKeyDown = (e: React.KeyboardEvent) => {
    const page = Math.max(1, Math.floor(height / ROW) - 2)
    const keys: Record<string, number> = { ArrowDown: 1, ArrowUp: -1, PageDown: page, PageUp: -page, Home: -1e9, End: 1e9, j: 1, k: -1 }
    if (e.key in keys && !e.ctrlKey && !e.metaKey && !e.altKey) { e.preventDefault(); move(keys[e.key]) }
    else if (e.key === 'Enter' && index >= pseudo) { const c = p.commits[index - pseudo]; if (c) p.onOpen(c) }
    else if ((e.key === 'ContextMenu' || (e.shiftKey && e.key === 'F10')) && index >= pseudo) {
      e.preventDefault()
      const c = p.commits[index - pseudo]
      const r = box.current!.getBoundingClientRect()
      if (c) p.onMenu({ clientX: r.left + 120, clientY: r.top + (index + 1) * ROW - box.current!.scrollTop + ROW, preventDefault() {} } as React.MouseEvent, c)
    }
  }

  const header = <div className="git-list-header sticky top-0 z-[1] flex items-center text-[11px] text-faint" style={{ height: ROW }}>
    <span className="min-w-0 flex-1 truncate pl-2">{p.graph ? 'Граф и сообщение' : 'Сообщение'}</span>
    {!p.compact && <span className="w-40 shrink-0 truncate px-2">Автор</span>}
    <span className={`${p.compact ? 'w-20' : 'w-36'} shrink-0 truncate px-2`}>Дата</span>
    {!p.compact && <span className="w-[74px] shrink-0 px-2">SHA</span>}
  </div>

  return <div ref={box} tabIndex={0} role="listbox" aria-label="Коммиты" aria-activedescendant={index >= 0 ? `git-row-${index}` : undefined}
    onKeyDown={onKeyDown} onScroll={(e) => setScroll(e.currentTarget.scrollTop)}
    className="git-commit-list relative h-full min-h-0 overflow-auto overscroll-contain outline-none">
    {header}
    {p.loading && !p.commits.length ? <div className="flex items-center justify-center gap-2 py-12 text-xs text-faint">{spinner()} Загрузка истории…</div>
      : !total ? <div className="py-12 text-center text-sm text-faint">{p.empty}</div>
      : <div style={{ height: total * ROW, position: 'relative' }}>
        {Array.from({ length: last - first }, (_, k) => {
          const i = first + k
          const top = i * ROW
          if (pseudo && i === 0) return <div key="changes" id="git-row-0" role="option" aria-selected={p.changesSelected} onClick={p.onSelectChanges}
            className={`git-row absolute inset-x-0 flex items-center ${p.changesSelected ? 'is-selected' : ''}`} style={{ top, height: ROW }}>
            <span className="flex shrink-0 items-center justify-center" style={{ width: graphWidth }}>
              <svg width={graphWidth} height={ROW} aria-hidden="true"><circle cx={LANE / 2 + 4} cy={ROW / 2} r={4.5} fill="none" stroke="var(--color-faint)" strokeWidth={2} strokeDasharray="2 2" />
                <line x1={LANE / 2 + 4} y1={ROW / 2 + 5} x2={LANE / 2 + 4} y2={ROW} stroke="var(--color-faint)" strokeWidth={2} strokeDasharray="2 3" /></svg>
            </span>
            <Pencil size={12} className="mr-1.5 shrink-0 text-warn" />
            <span className="min-w-0 flex-1 truncate text-[12.5px] text-warn">Незакоммиченные изменения · {p.changes}</span>
          </div>
          const c = p.commits[i - pseudo]
          const row = rows?.[i - pseudo]
          const badges = parseRefs(c.refs, p.remotes, p.upstreams)
          const isHead = c.hash === p.head
          const stash = c.refs.some((r) => r === 'refs/stash')
          return <div key={c.hash} id={`git-row-${i}`} role="option" aria-selected={c.hash === p.selected}
            onClick={(e) => { if ((e.ctrlKey || e.metaKey) && p.onCompare && p.selected && p.selected !== c.hash) p.onCompare(c.hash); else p.onSelect(c.hash) }}
            onDoubleClick={() => p.onOpen(c)}
            onContextMenu={(e) => { e.preventDefault(); p.onSelect(c.hash); p.onMenu(e, c) }}
            className={`git-row absolute inset-x-0 flex items-center ${c.hash === p.selected ? 'is-selected' : ''} ${c.hash === p.compare ? 'is-compare' : ''}`} style={{ top, height: ROW }}>
            {row && <Lanes row={row} width={graphWidth} head={isHead} />}
            <span className={`flex min-w-0 flex-1 items-center gap-1.5 ${row ? 'pl-1' : 'pl-2'}`}>
              {badges.length > 0 && <span className="flex max-w-[55%] shrink-0 items-center gap-1 overflow-hidden">
                {badges.slice(0, BADGES).map((b) => <RefPill key={b.kind + b.name} badge={b} onMenu={p.onRefMenu} onClick={p.onRefOpen} />)}
                {badges.length > BADGES && <span title={badges.slice(BADGES).map((b) => b.name).join('\n')} className="git-ref is-remote is-more">+{badges.length - BADGES}</span>}
              </span>}
              {stash && <Archive size={12} className="shrink-0 text-faint" />}
              <span className={`min-w-0 truncate text-[12.5px] ${isHead ? 'font-semibold' : ''} ${c.parents.length > 1 ? 'text-muted' : ''}`} title={c.subject}>{c.subject || '(без сообщения)'}</span>
              {c.unpushed && <span title="Коммит ещё не отправлен на сервер" className="shrink-0 rounded-sm bg-accent/15 px-1 text-[10px] text-accent">↑</span>}
            </span>
            {!p.compact && <span className="flex w-40 shrink-0 items-center gap-1.5 truncate px-2 text-[12px] text-muted" title={`${c.author} <${c.email}>`}>
              <Avatar name={c.author} email={c.email} size={16} /><span className="truncate">{c.author}</span>
            </span>}
            <span className={`${p.compact ? 'w-20' : 'w-36'} shrink-0 truncate px-2 text-[12px] text-muted`} title={`${c.author} · ${formatDate(c.date, true)}`}>{formatDate(c.date, false, p.compact)}</span>
            {!p.compact && <span className="w-[74px] shrink-0 px-2 font-mono text-[11.5px] text-faint">{c.short}</span>}
          </div>
        })}
      </div>}
    {p.loadingMore && <div className="flex items-center justify-center gap-2 py-2 text-xs text-faint">{spinner(12)} Загрузка…</div>}
  </div>
})
