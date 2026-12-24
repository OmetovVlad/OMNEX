import { Bot, BookOpen, Building2, Check, Globe, Maximize2, Menu, MessageSquare, Pencil, Play, Square, Terminal, Users, Wrench, X, type LucideIcon } from '../lib/icons'
import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type MouseEvent as ReactMouseEvent, type PointerEvent as ReactPointerEvent } from 'react'
import { closeTool, openOffice, openSessionAgent, select, toggleSidebar, useStore } from '../store'
import { MAP, ROOMS, ZONE_ORDER, labelAnchor, pathLength, route, slotPoint, type MapZone, type Point } from '../lib/office-map'
import { ENGINE_COLOR, PERSON_SIZE, ROBOT_SIZE, SMOKE_CYCLE_MS, accountColor, hash, sheet, type Look, type SpriteState } from '../lib/office-sprites'
import { ENGINE_NAME, accountLabel, folderLabel, sessionFolder } from '../lib/sessions'
import { duration, plural, tokens } from '../lib/format'
import { MIN_DWELL, settleStage, stepStages, type Stages } from '../lib/office-stage'
import { useElementSize } from '../lib/use-element-size'
import { OfficeFx } from './OfficeFx'
import { useAccountLimits, useLimitRows } from './Limits'
import type { AccountInfo, AgentEngine, Engine, OfficeAgent, OfficeEvent, OfficeZone, SessionInfo } from '../types'

// Агенты без работы дольше этого не показываются в лаунже, только в списке.
const LOUNGE_HOURS = 6
const SLEEP_AFTER = 30 * 60
const reducedMotion = () => window.matchMedia?.('(prefers-reduced-motion: reduce)').matches

type Bubble = 'think' | 'write' | 'wait' | 'done' | 'error' | 'sleep' | OfficeZone
type Entity = {
  id: string; sid: string; look: Look; zone: MapZone; state: SpriteState
  bubble: Bubble | null; title: string; caption: string; robot: boolean; running: boolean
}

const ZONE_ICON: Record<OfficeZone, LucideIcon> = {
  lounge: Building2, desk: Pencil, library: BookOpen, terminal: Terminal,
  web: Globe, workshop: Wrench, meeting: Users, reception: MessageSquare,
}

const now = () => Date.now() / 1000

function useClock(active: boolean) {
  const [, tick] = useState(0)
  useEffect(() => {
    if (!active) return
    const timer = setInterval(() => tick((n) => n + 1), 1000)
    return () => clearInterval(timer)
  }, [active])
  return now()
}

function since(seconds: number) {
  const s = Math.max(0, Math.round(seconds))
  if (s < 60) return `${s} с`
  if (s < 3600) return `${Math.floor(s / 60)} мин ${s % 60 ? `${s % 60} с` : ''}`.trim()
  return `${Math.floor(s / 3600)} ч ${Math.floor((s % 3600) / 60)} мин`
}

function short(text: string, max: number) {
  return text.length > max ? text.slice(0, max - 1).trimEnd() + '…' : text
}

function clock(at: number) {
  return new Date(at * 1000).toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit', second: '2-digit' })
}

// ---------- подписи ----------
type Names = { title: (sid: string) => string; project: (sid: string) => string; account: (id: string | null) => string }

function useNames(): Names {
  const sessions = useStore((s) => s.sessions)
  const accounts = useStore((s) => s.accounts)
  const projects = useStore((s) => s.projects)
  return useMemo(() => {
    const bySid = new Map<string, SessionInfo>(sessions.map((s) => [s.id, s]))
    const byAccount = new Map<string, AccountInfo>(accounts.map((a) => [a.id, a]))
    const byProject = new Map(projects.map((p) => [p.id, p]))
    return {
      title: (sid) => DEMO_TITLES[sid] || (bySid.get(sid)?.job ? `⏰ ${bySid.get(sid)!.job!.name}` : bySid.get(sid)?.title) || 'Новый чат',
      project: (sid) => {
        if (DEMO_PROJECTS[sid]) return DEMO_PROJECTS[sid]
        const session = bySid.get(sid)
        const project = session?.projectId ? byProject.get(session.projectId) : undefined
        return project ? project.name : folderLabel(sessionFolder(session) || null)
      },
      account: (id) => {
        const account = id ? byAccount.get(id) : undefined
        return account ? accountLabel(account) : DEMO_ACCOUNTS[id || ''] || 'аккаунт по умолчанию'
      },
    }
  }, [sessions, accounts, projects])
}

// ---------- сущности на карте ----------
/**
 * Перекур: свободный агент из лаунжа раз в 5–9 минут выходит в курилку на минуту-полторы.
 * Расписание своё у каждого (от id), поэтому выходят не все разом, и одинаково на всех экранах.
 */
function onSmokeBreak(sid: string, t: number) {
  const h = hash(`smoke:${sid}`)
  const period = 300 + (h % 240)
  const length = 60 + ((h >>> 9) % 45)
  return (t + (h >>> 3) % period) % period < length
}

function entitiesOf(agents: OfficeAgent[], names: Names, t: number): Entity[] {
  const out: Entity[] = []
  for (const a of agents) {
    const look: Look = { kind: 'person', engine: a.engine, seed: a.sid, account: a.account }
    const fresh = t - a.since < 90
    let state: SpriteState = 'work'
    let bubble: Bubble | null = a.zone
    if (a.phase === 'waiting') { state = 'wave'; bubble = 'wait' }
    else if (a.phase === 'thinking') bubble = 'think'
    else if (a.phase === 'writing') bubble = 'write'
    else if (!a.running) {
      const idle = t - a.updated
      state = idle > SLEEP_AFTER ? 'sleep' : 'idle'
      bubble = a.phase === 'error' && fresh ? 'error' : a.phase === 'done' && fresh ? 'done' : idle > SLEEP_AFTER ? 'sleep' : null
    }
    const title = names.title(a.sid)
    // Только что закончил — сначала посидит в лаунже с галочкой, потом можно и на перекур.
    const smoking = a.zone === 'lounge' && !a.running && a.phase !== 'waiting' && t - a.updated > 20 && onSmokeBreak(a.sid, t)
    out.push({ id: a.sid, sid: a.sid, look, zone: smoking ? 'smoke' : a.zone, state: smoking ? 'smoke' : state,
      bubble: smoking ? null : bubble, title, robot: false, running: a.running,
      caption: smoking ? `${title} — вышел в курилку` : `${title} — ${a.action}${a.detail ? `: ${a.detail}` : ''}` })
    for (const sub of a.subagents) {
      out.push({
        id: `${a.sid}:${sub.id}`, sid: a.sid, zone: sub.zone, state: 'work', bubble: null, robot: true, running: true,
        look: { kind: 'robot', engine: a.engine, seed: sub.id, account: a.account }, title: sub.type,
        caption: `${sub.kind === 'shell' ? 'Фоновая команда' : 'Субагент'} ${sub.type} (${title}) — ${sub.action}${sub.detail ? `: ${sub.detail}` : ''}`,
      })
    }
  }
  return out
}

/** Места в комнатах закрепляются за персонажем, пока он в ней: соседи не переставляются. */
function useSlots(entities: Entity[]) {
  const memory = useRef(new Map<MapZone, Map<string, number>>())
  return useMemo(() => {
    const result = new Map<string, Point>()
    for (const zone of ZONE_ORDER) {
      const here = entities.filter((e) => e.zone === zone)
      const prev = memory.current.get(zone) ?? new Map<string, number>()
      const next = new Map<string, number>()
      for (const e of here) if (prev.has(e.id)) next.set(e.id, prev.get(e.id)!)
      const taken = new Set(next.values())
      for (const e of here) {
        if (next.has(e.id)) continue
        let slot = 0
        while (taken.has(slot)) slot++
        taken.add(slot)
        next.set(e.id, slot)
      }
      memory.current.set(zone, next)
      for (const [id, slot] of next) result.set(id, slotPoint(zone, slot))
    }
    return result
  }, [entities])
}

// ---------- персонаж ----------
const Sprite = memo(function Sprite({ look, state, scale, flip }: { look: Look; state: SpriteState; scale: number; flip: boolean }) {
  const s = sheet(look, state)
  const style = {
    width: s.w * scale, height: s.h * scale,
    backgroundImage: `url(${s.url})`,
    backgroundSize: `${s.w * s.frames * scale}px ${s.h * scale}px`,
    '--sheet-w': `${s.w * s.frames * scale}px`,
    '--frames': s.frames,
    '--frame-ms': `${s.ms * s.frames}ms`,
    transform: flip ? 'scaleX(-1)' : undefined,
  } as CSSProperties
  return <div className={`office-sprite ${s.frames > 1 ? 'is-animated' : ''}`} style={style} />
})

function BubbleIcon({ bubble }: { bubble: Bubble }) {
  if (bubble === 'think') return <span className="office-dots">…</span>
  if (bubble === 'sleep') return <span className="office-zzz">z</span>
  if (bubble === 'wait') return <span className="font-bold">!</span>
  const Icon = bubble === 'write' ? Pencil : bubble === 'done' ? Check : bubble === 'error' ? X : ZONE_ICON[bubble]
  return <Icon size={11} strokeWidth={2.6} />
}

// ---------- очередь переходов ----------
/** Карта показывает агентов через очередь переходов (см. office-stage): без разворотов на полпути. */
function useStaged(entities: Entity[]) {
  const stages = useRef<Stages<Entity>>(new Map())
  const [, bump] = useState(0)
  const { shown, wake } = stepStages(stages.current, entities, Date.now())
  useEffect(() => {
    if (wake === Infinity) return
    const timer = setTimeout(() => bump((n) => n + 1), Math.max(16, wake - Date.now()))
    return () => clearTimeout(timer)
  })
  const settled = useCallback((id: string) => {
    if (settleStage(stages.current, id, Date.now())) setTimeout(() => bump((n) => n + 1), MIN_DWELL + 16)
  }, [])
  return { shown, settled }
}

function Walker({ entity, target, scale, selected, onSelect, onSettled }: {
  entity: Entity; target: Point; scale: number; selected: boolean; onSelect: (sid: string) => void
  onSettled: (id: string) => void
}) {
  const el = useRef<HTMLButtonElement>(null)
  const pos = useRef<Point | null>(null)
  const current = useRef<Animation | null>(null)
  const [walking, setWalking] = useState<'left' | 'right' | null>(null)
  const size = entity.robot ? ROBOT_SIZE : PERSON_SIZE

  useLayoutEffect(() => {
    const node = el.current
    if (!node) return
    const place = (p: Point) => `translate(${Math.round((p.x - size.w / 2) * scale)}px, ${Math.round((p.y - size.h) * scale)}px)`
    let from = pos.current
    if (current.current && current.current.playState === 'running') {
      // Новая цель посреди пути: идём с того места, где персонаж сейчас, а не из старой точки назначения
      const m = new DOMMatrixReadOnly(getComputedStyle(node).transform)
      from = { x: m.m41 / scale + size.w / 2, y: m.m42 / scale + size.h }
    }
    pos.current = target
    current.current = null
    node.getAnimations().forEach((a) => a.cancel())
    node.style.transform = place(target)
    if (!from || (from.x === target.x && from.y === target.y) || reducedMotion()) {
      setWalking(null)
      onSettled(entity.id)
      return
    }
    const path = route(from, target)
    const total = pathLength(path)
    let walked = 0
    const frames = path.map((p, i) => {
      if (i) walked += Math.hypot(p.x - path[i - 1].x, p.y - path[i - 1].y)
      return { transform: place(p), offset: total ? walked / total : 1 }
    })
    const anim = node.animate(frames, { duration: Math.min(12000, Math.max(500, (total / 55) * 1000)), easing: 'linear' })
    current.current = anim
    setWalking(target.x < from.x ? 'left' : 'right')
    // События старой анимации приходят асинхронно, уже после запуска новой: учитываем только текущую
    const stop = () => { if (current.current === anim) setWalking(null) }
    anim.onfinish = () => { if (current.current === anim) { setWalking(null); onSettled(entity.id) } }
    anim.oncancel = stop
  }, [target.x, target.y, scale, size.w, size.h])

  const state: SpriteState = walking ? 'walk' : entity.state
  return (
    <button
      ref={el}
      type="button"
      title={entity.caption}
      aria-label={entity.caption}
      onClick={() => onSelect(entity.sid)}
      className={`office-walker ${selected ? 'is-selected' : ''} ${entity.robot ? 'is-robot' : ''}`}
      style={{ zIndex: Math.round(target.y) + (walking ? 300 : 0) + (selected ? 400 : 0) }}
    >
      {/* key: при смене состояния анимация кадров начинается с первого кадра — дым идёт в такт затяжке */}
      <Sprite key={state} look={entity.look} state={state} scale={scale} flip={walking === 'left'} />
      {state === 'smoke' && (
        <span className="office-smoke" style={{ '--px': `${scale}px`, '--cycle': `${SMOKE_CYCLE_MS}ms` } as CSSProperties}>
          <i className="is-wisp" /><i className="is-wisp" /><i /><i className="is-big" /><i className="is-late" />
        </span>
      )}
      {!walking && entity.bubble && (
        <span className={`office-bubble is-${entity.bubble === 'wait' ? 'wait' : entity.bubble === 'error' ? 'error' : 'plain'}`}>
          <BubbleIcon bubble={entity.bubble} />
        </span>
      )}
      {selected && <span className="office-tag">{entity.title}</span>}
    </button>
  )
}

// Сколько пикселей карты помещается на экране: на широком — четыре зоны, уже — меньше, но не мельче ×2.
const MIN_SCALE = 2, MAX_SCALE = 3, VISIBLE_W = 376

function OfficeMap({ entities: live, selected, onSelect, demo }: {
  entities: Entity[]; selected: string | null; onSelect: (sid: string) => void; demo: boolean
}) {
  const { shown: entities, settled } = useStaged(live)
  const scroller = useRef<HTMLDivElement>(null)
  const { width } = useElementSize(scroller)
  const scale = width ? Math.max(MIN_SCALE, Math.min(MAX_SCALE, width / VISIBLE_W)) : 0
  const slots = useSlots(entities)
  const counts = useMemo(() => {
    const out: Partial<Record<MapZone, number>> = {}
    for (const e of entities) if (!e.robot) out[e.zone] = (out[e.zone] || 0) + 1
    return out
  }, [entities])
  // Где сейчас кипит работа: экраны и серверы в этих зонах оживают сильнее
  const busyKey = entities.filter((e) => e.running).map((e) => e.zone).sort().join(',')
  const busy = useMemo(() => {
    const out: Partial<Record<MapZone, number>> = {}
    for (const zone of busyKey ? busyKey.split(',') as MapZone[] : []) out[zone] = (out[zone] || 0) + 1
    return out
  }, [busyKey])
  const label = { fontSize: Math.max(8, Math.min(11, scale * 4.2)) }

  // Выбрали агента в списке, а он за краем карты — подкручиваем карту к нему.
  const target = selected ? entities.find((e) => e.sid === selected && !e.robot) : undefined
  const targetX = target ? (slots.get(target.id) ?? slotPoint(target.zone, 0)).x : null
  useEffect(() => {
    const node = scroller.current
    if (!node || targetX === null || !scale) return
    const x = targetX * scale
    if (x < node.scrollLeft + 40 || x > node.scrollLeft + node.clientWidth - 40) {
      node.scrollTo({ left: x - node.clientWidth / 2, behavior: reducedMotion() ? 'auto' : 'smooth' })
    }
  }, [targetX, scale])

  // Мышью карту можно тащить, как в играх; на тачскрине работает обычная прокрутка.
  const drag = useRef<{ x: number; left: number; moved: boolean } | null>(null)
  const onPointerDown = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (e.pointerType !== 'mouse' || e.button !== 0 || !scroller.current) return
    drag.current = { x: e.clientX, left: scroller.current.scrollLeft, moved: false }
  }
  const onPointerMove = (e: ReactPointerEvent<HTMLDivElement>) => {
    const d = drag.current, node = scroller.current
    if (!d || !node) return
    const dx = e.clientX - d.x
    if (!d.moved && Math.abs(dx) < 4) return
    if (!d.moved) { d.moved = true; node.setPointerCapture(e.pointerId); node.classList.add('is-dragging') }
    node.scrollLeft = d.left - dx
  }
  const dragged = useRef(false)
  const onPointerUp = (e: ReactPointerEvent<HTMLDivElement>) => {
    const d = drag.current, node = scroller.current
    drag.current = null
    if (!d?.moved || !node) return
    node.classList.remove('is-dragging')
    if (node.hasPointerCapture(e.pointerId)) node.releasePointerCapture(e.pointerId)
    // клик, который придёт следом за отпусканием кнопки, не должен выбирать персонажа
    dragged.current = true
    setTimeout(() => { dragged.current = false }, 0)
  }
  const onClickCapture = (e: ReactMouseEvent) => { if (dragged.current) e.stopPropagation() }

  return (
    <div ref={scroller} className="office-map-scroll" onPointerDown={onPointerDown} onPointerMove={onPointerMove}
      onPointerUp={onPointerUp} onPointerCancel={onPointerUp} onClickCapture={onClickCapture}>
      <div className="office-map" style={scale ? { width: MAP.w * scale, height: MAP.h * scale } : { height: MAP.h * MIN_SCALE }}>
        <img src={MAP.src} alt="" draggable={false} className="office-floor" />
        <OfficeFx busy={busy} demo={demo} />
        {scale > 0 && ZONE_ORDER.map((zone) => {
          const a = labelAnchor(zone)
          return (
            <div key={zone} className="office-room" title={`${ROOMS[zone].name}: ${ROOMS[zone].hint}`}
              style={{ left: a.x * scale, top: a.y * scale, ...label }}>
              {ROOMS[zone].name}{counts[zone] ? <b>{counts[zone]}</b> : null}
            </div>
          )
        })}
        {scale > 0 && entities.map((e) => (
          <Walker key={e.id} entity={e} target={slots.get(e.id) ?? slotPoint(e.zone, 0)} scale={scale} onSettled={settled}
            selected={selected === e.sid && !e.robot} onSelect={onSelect} />
        ))}
      </div>
    </div>
  )
}

// ---------- карточки ----------
function Avatar({ agent, size = 3 }: { agent: Pick<OfficeAgent, 'engine' | 'sid' | 'account'>; size?: number }) {
  return <div className="office-avatar" style={{ width: PERSON_SIZE.w * size, height: PERSON_SIZE.h * size }}>
    <Sprite look={{ kind: 'person', engine: agent.engine, seed: agent.sid, account: agent.account }} state="idle" scale={size} flip={false} />
  </div>
}

function phaseTone(a: OfficeAgent) {
  if (a.phase === 'waiting') return 'text-warn'
  if (a.phase === 'error') return 'text-bad'
  if (a.running) return 'text-ok'
  return 'text-faint'
}

function quotaText(a: OfficeAgent) {
  return a.quota.filter((q) => q.delta !== null && q.delta > 0)
    .map((q) => `${q.name || (q.key === 'five_hour' ? '5 ч' : q.key === 'seven_day' ? 'неделя' : q.key)} +${q.delta} п.п.`).join(' · ')
}

function AgentRow({ agent, names, selected, onSelect, t }: {
  agent: OfficeAgent; names: Names; selected: boolean; onSelect: (sid: string) => void; t: number
}) {
  const title = names.title(agent.sid)
  const usage = agent.result?.usage
  const spent = usage ? (usage.output_tokens ?? 0) : 0
  const quota = quotaText(agent)
  return (
    <li id={`office-agent-${agent.sid}`}>
      <button type="button" onClick={() => onSelect(agent.sid)} aria-pressed={selected}
        className={`office-row ${selected ? 'is-selected' : ''}`}>
        <Avatar agent={agent} size={2} />
        <span className="min-w-0 flex-1">
          <span className="flex items-start gap-1.5">
            <span className="min-w-0 text-[13px] leading-snug font-medium text-fg [overflow-wrap:anywhere]">{title}</span>
            {agent.subagents.length > 0 && <span className="office-chip" title="Субагенты"><Bot size={11} />{agent.subagents.length}</span>}
          </span>
          <span className={`block text-xs [overflow-wrap:anywhere] ${phaseTone(agent)}`}>
            {agent.action}{agent.detail ? ` · ${agent.detail}` : ''}
          </span>
          <span className="block text-[11px] text-faint [overflow-wrap:anywhere]">
            {ENGINE_NAME[agent.engine]} · {names.account(agent.account)}
            {agent.running && agent.turnStarted ? ` · ${since(t - agent.turnStarted)}` : !agent.running && agent.updated ? ` · ${since(t - agent.updated)} назад` : ''}
          </span>
        </span>
      </button>
      {selected && (
        <div className="office-details">
          <dl>
            <dt>Проект</dt><dd>{names.project(agent.sid)}</dd>
            {agent.model && <><dt>Модель</dt><dd>{agent.model}</dd></>}
            <dt>Зона</dt><dd>{ROOMS[agent.zone].name} · {since(t - agent.since)}</dd>
            {agent.turnStarted && <><dt>{agent.running ? 'Ход идёт' : 'Последний ход'}</dt>
              <dd>{agent.running ? since(t - agent.turnStarted) : agent.result?.duration_ms ? duration(agent.result.duration_ms) : '—'} · {agent.turnTools} {plural(agent.turnTools, 'вызов', 'вызова', 'вызовов')}</dd></>}
            {spent > 0 && <><dt>Токены</dt><dd>выход {tokens(spent)}{usage?.input_tokens ? ` · вход ${tokens(usage.input_tokens)}` : ''}</dd></>}
            {quota && <><dt>Лимит за ход</dt><dd title="Общий лимит аккаунта: включает параллельные чаты этого аккаунта">{quota}</dd></>}
          </dl>
          {agent.subagents.length > 0 && (
            <ul className="mt-2 space-y-1">
              {agent.subagents.map((s) => (
                <li key={s.id}>
                  <button type="button" title="Открыть ленту субагента" disabled={agent.sid.startsWith('demo-')}
                    onClick={() => openSessionAgent(agent.sid, s.id)}
                    className="flex w-full items-center gap-1.5 rounded-sm text-left text-xs text-muted enabled:hover:text-fg">
                    {s.kind === 'shell' ? <Terminal size={12} className="shrink-0 text-accent" /> : <Bot size={12} className="shrink-0 text-accent" />}
                    <span className="min-w-0 [overflow-wrap:anywhere]"><b className="font-medium text-fg">{s.type}</b> · {s.action}{s.detail ? `: ${s.detail}` : ''}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
          {!agent.sid.startsWith('demo-') && (
            <button type="button" onClick={() => select(agent.sid)} className="office-open">
              <MessageSquare size={14} /> Открыть чат
            </button>
          )}
        </div>
      )}
    </li>
  )
}

function AccountCard({ account, agents, demo }: { account: AccountInfo; agents: OfficeAgent[]; demo: boolean }) {
  const cli = account.engine === 'api' || demo ? null : (account.engine as Engine)
  const limits = useAccountLimits(cli, account.id)
  const { list } = useLimitRows(limits)
  const busy = agents.filter((a) => a.running).length
  return (
    <div className="office-account">
      <div className="flex items-center gap-2">
        <span className="office-swatch" style={{ background: ENGINE_COLOR[account.engine][0], boxShadow: `inset 0 -3px 0 ${accountColor(account.id)}` }} />
        <span className="min-w-0 flex-1">
          <span className="block text-[13px] font-medium [overflow-wrap:anywhere]">{accountLabel(account)}</span>
          <span className="block text-[11px] text-faint">
            {ENGINE_NAME[account.engine]} · {busy ? `работают ${busy}` : agents.length ? 'все свободны' : 'нет агентов'}
          </span>
        </span>
      </div>
      {list.filter((r) => ['five_hour', 'seven_day', 'primary', 'secondary'].includes(r.key)).map((r) => (
        <div key={r.key} className="mt-1.5">
          <div className="flex justify-between text-[11px] text-muted"><span>{r.name}</span><span className="tabular-nums">{r.pct}%</span></div>
          <div className="office-bar"><i style={{ width: `${Math.min(100, r.pct)}%` }} className={r.pct >= 90 ? 'bg-bad' : r.pct >= 70 ? 'bg-warn' : 'bg-ok'} /></div>
        </div>
      ))}
    </div>
  )
}

function Feed({ feed, names, onSelect }: { feed: OfficeEvent[]; names: Names; onSelect: (sid: string) => void }) {
  const list = feed.slice(-40).reverse()
  if (!list.length) return <p className="px-1 text-xs text-faint">Событий пока нет. Отправьте задачу в любой чат — агент придёт на рабочее место.</p>
  return (
    <ol className="space-y-0.5">
      {list.map((e) => {
        const Icon = e.sub ? Bot : ZONE_ICON[e.zone] ?? Building2
        return (
          <li key={e.id}>
            <button type="button" onClick={() => onSelect(e.sid)} className={`office-event is-${e.kind}`}>
              <span className="tabular-nums text-faint">{clock(e.at).slice(0, 5)}</span>
              <Icon size={12} className="mt-0.5 shrink-0" />
              <span className="min-w-0 flex-1">
                <span className="font-medium text-fg [overflow-wrap:anywhere]">{short(names.title(e.sid), 40)}</span>
                {e.sub && <span className="text-faint"> · {e.sub}</span>}
                <span className="text-muted"> — {e.text}</span>
              </span>
            </button>
          </li>
        )
      })}
    </ol>
  )
}

/** Плашка под картой: кто выбран и что делает — без прокрутки к списку. */
function Spotlight({ agent, names, t, onClose }: { agent: OfficeAgent; names: Names; t: number; onClose: () => void }) {
  return (
    <div className="office-spotlight" role="status">
      <Avatar agent={agent} size={2} />
      <div className="min-w-0 flex-1">
        <div className="text-sm leading-snug font-medium [overflow-wrap:anywhere]">{names.title(agent.sid)}</div>
        <div className={`text-xs [overflow-wrap:anywhere] ${phaseTone(agent)}`}>
          {ROOMS[agent.zone].name} · {agent.action}{agent.detail ? `: ${agent.detail}` : ''}
          {agent.running && agent.turnStarted ? ` · ход ${since(t - agent.turnStarted)}` : ''}
        </div>
      </div>
      {!agent.sid.startsWith('demo-') && (
        <button type="button" onClick={() => select(agent.sid)} className="office-open !mt-0"><MessageSquare size={14} /> Открыть чат</button>
      )}
      <button type="button" onClick={onClose} aria-label="Снять выбор" className="rounded-md p-1.5 text-faint hover:bg-surface2 hover:text-fg"><X size={15} /></button>
    </div>
  )
}

// ---------- демонстрация ----------
const DEMO_TITLES: Record<string, string> = {
  'demo-1': 'Рефакторинг авторизации', 'demo-2': 'Обзор PR #42', 'demo-3': 'Парсер прайс-листов',
  'demo-4': 'Telegram-бот: уведомления', 'demo-5': 'Отчёт по продажам', 'demo-6': 'Ночной бэкап',
}
const DEMO_PROJECTS: Record<string, string> = {
  'demo-1': 'claude-web', 'demo-2': 'claude-web', 'demo-3': 'shop-sync', 'demo-4': 'soundlink-bot', 'demo-5': 'analytics', 'demo-6': 'infra',
}
const DEMO_ACCOUNTS: Record<string, string> = { 'demo-a': 'Claude · работа', 'demo-b': 'Claude · личный', 'demo-c': 'Codex · команда', 'demo-d': 'OpenRouter' }
const DEMO_STEPS: [OfficeAgent['phase'], OfficeZone, string, string][] = [
  ['thinking', 'desk', 'Размышляет', ''],
  ['tool', 'library', 'Изучает код', 'src/auth/session.ts'],
  ['tool', 'terminal', 'Выполняет команду', 'npm run test'],
  ['tool', 'desk', 'Правит файлы', 'store.ts'],
  ['tool', 'web', 'Работает в браузере', 'browser · navigate'],
  ['tool', 'workshop', 'MCP · linear', 'save_issue'],
  ['tool', 'meeting', 'Поручает субагенту', 'Проверить тесты'],
  ['writing', 'desk', 'Пишет ответ', ''],
  ['waiting', 'reception', 'Ждёт вашего разрешения', 'Bash'],
]

function demoAgents(): OfficeAgent[] {
  const t = now()
  const base = (sid: string, engine: AgentEngine, account: string): OfficeAgent => ({
    sid, engine, account, model: engine === 'codex' ? 'gpt-5.5-codex' : engine === 'api' ? 'deepseek-v4' : 'claude-opus-5-5',
    running: false, phase: 'idle', zone: 'lounge', action: 'Отдыхает', detail: '', since: t, updated: t - 600,
    turnStarted: null, turnTools: 0, subagents: [], result: null, quota: [],
  })
  return [base('demo-1', 'claude', 'demo-a'), base('demo-2', 'claude', 'demo-b'), base('demo-3', 'codex', 'demo-c'),
    base('demo-4', 'claude', 'demo-a'), base('demo-5', 'api', 'demo-d'), { ...base('demo-6', 'codex', 'demo-c'), updated: t - 3 * 3600 }]
}

function useDemo(on: boolean) {
  const [state, setState] = useState<{ agents: OfficeAgent[]; feed: OfficeEvent[] }>({ agents: [], feed: [] })
  useEffect(() => {
    if (!on) return
    let agents = demoAgents()
    let feed: OfficeEvent[] = []
    setState({ agents, feed })
    const step = () => {
      const t = now()
      const i = Math.floor(Math.random() * 5)
      const a = agents[i]
      const log = (text: string, kind: OfficeEvent['kind'], zone: OfficeZone, sub?: string) =>
        feed = [...feed, { id: feed.length ? feed[feed.length - 1].id + 1 : 1, at: t, sid: a.sid, engine: a.engine, account: a.account, text, kind, zone, sub }].slice(-80)
      let next: OfficeAgent
      if (!a.running) {
        next = { ...a, running: true, phase: 'thinking', zone: 'desk', action: 'Взял задачу', detail: '', since: t, updated: t, turnStarted: t, turnTools: 0, quota: [] }
        log('Взял задачу', 'start', 'desk')
      } else if (Math.random() < .16) {
        const took = t - (a.turnStarted || t)
        next = { ...a, running: false, phase: 'done', zone: 'lounge', action: 'Закончил', detail: '', since: t, updated: t, subagents: [],
          result: { duration_ms: took * 1000, usage: { output_tokens: 1200 + Math.round(Math.random() * 9000), input_tokens: 40000 }, is_error: false },
          quota: [{ key: 'five_hour', name: '5 ч', delta: Math.round(Math.random() * 30) / 10, used: 42 }] }
        log(`Закончил за ${since(took)}`, 'done', 'lounge')
      } else {
        const [phase, zone, action, detail] = DEMO_STEPS[Math.floor(Math.random() * DEMO_STEPS.length)]
        let subagents = a.subagents
        if (zone === 'meeting' && subagents.length < 2) {
          subagents = [...subagents, { id: `s${Math.round(t * 10)}`, type: ['Explore', 'code-reviewer', 'Plan'][subagents.length % 3], action: 'Изучает код', zone: 'library', detail: 'grep "useStore"', updated: t }]
        } else if (subagents.length && Math.random() < .5) {
          const [sz, sa] = ([['library', 'Изучает код'], ['terminal', 'Выполняет команду'], ['web', 'Ищет в интернете']] as const)[Math.floor(Math.random() * 3)]
          subagents = subagents.map((s, k) => (k === 0 ? { ...s, zone: sz, action: sa, updated: t } : s))
          if (Math.random() < .3) subagents = subagents.slice(1)
        }
        next = { ...a, phase, zone, action, detail, since: t, updated: t, turnTools: a.turnTools + (phase === 'tool' ? 1 : 0), subagents }
        log(action + (detail ? `: ${detail}` : ''), phase === 'waiting' ? 'waiting' : 'tool', zone)
      }
      agents = agents.map((x, k) => (k === i ? next : x))
      setState({ agents, feed })
    }
    for (let k = 0; k < 6; k++) step()
    const timer = setInterval(step, 1700)
    return () => clearInterval(timer)
  }, [on])
  return state
}

// ---------- страница ----------
/** Офис агентов: отдельная страница или компактная панель справа от чата (compact). */
export function Office({ compact = false, onClose }: { compact?: boolean; onClose?: () => void }) {
  const office = useStore((s) => s.office)
  const accounts = useStore((s) => s.accounts)
  const names = useNames()
  const [demo, setDemo] = useState(false)
  const [filter, setFilter] = useState<string | null>(null)
  const [selected, setSelected] = useState<string | null>(null)
  const fake = useDemo(demo)
  const source = demo ? fake.agents : Object.values(office.agents)
  const feed = demo ? fake.feed : office.feed
  const t = useClock(true)
  const minute = Math.floor(t / 60)

  const agents = useMemo(() => {
    const limit = minute * 60 - LOUNGE_HOURS * 3600
    return source
      .filter((a) => !filter || a.account === filter)
      .filter((a) => a.running || a.updated >= limit)
      // Порядок не прыгает от каждого вызова: ждущие ответа, работающие по началу хода, свободные по времени
      .sort((a, b) => Number(b.phase === 'waiting') - Number(a.phase === 'waiting') || Number(b.running) - Number(a.running)
        || (a.running ? (a.turnStarted || 0) - (b.turnStarted || 0) : b.updated - a.updated) || a.sid.localeCompare(b.sid))
  }, [source, filter, minute])
  // карта пересчитывается при смене состояния агентов, а не каждую секунду
  const entities = useMemo(() => entitiesOf(agents, names, now()), [agents, names, minute])

  const working = agents.filter((a) => a.running).length
  const waiting = agents.filter((a) => a.phase === 'waiting').length
  const subs = agents.reduce((n, a) => n + a.subagents.length, 0)
  const accountList = useMemo(() => {
    if (demo) {
      return Object.entries(DEMO_ACCOUNTS).map(([id, name], i) => ({ id, name, email: null, engine: (['claude', 'claude', 'codex', 'api'] as const)[i], kind: 'api', status: 'ok', isDefault: false }) as AccountInfo)
    }
    return accounts.filter((a) => a.status === 'ok' || source.some((x) => x.account === a.id))
  }, [accounts, demo, source])
  const pick = (sid: string) => setSelected((cur) => (cur === sid ? null : sid))
  const chosen = selected ? agents.find((a) => a.sid === selected) : undefined
  const pad = compact ? 'px-3' : 'px-4 md:px-6'

  return (
    <div className={`${compact ? 'office-panel' : 'office-page'} flex h-full min-w-0 flex-1 flex-col overflow-x-hidden overflow-y-auto`}>
      <header className={`pt-safe flex shrink-0 flex-wrap items-center gap-x-4 gap-y-2 ${pad} ${compact ? 'pt-3' : 'pt-4'} pb-2`}>
        {!compact && (
          <button className="rounded-md p-1.5 text-muted hover:bg-surface2 md:hidden" onClick={() => toggleSidebar(true)} aria-label="Меню">
            <Menu size={19} />
          </button>
        )}
        <div className="min-w-0 flex-1">
          <h1 className={`flex items-center gap-2 font-semibold tracking-tight ${compact ? 'text-sm' : 'text-lg'}`}><Building2 size={compact ? 16 : 19} className="text-accent" /> Офис агентов</h1>
          {!compact && <p className="text-xs text-faint">Все чаты и аккаунты Claude, Codex и API: кто чем занят прямо сейчас</p>}
        </div>
        {compact && (
          <div className="flex items-center gap-0.5">
            <button type="button" onClick={() => { closeTool(); openOffice() }} title="Развернуть на всю страницу" aria-label="Развернуть на всю страницу"
              className="rounded-md p-1.5 text-faint hover:bg-surface2 hover:text-fg"><Maximize2 size={15} /></button>
            <button type="button" onClick={onClose} title="Закрыть" aria-label="Закрыть панель офиса"
              className="rounded-md p-1.5 text-faint hover:bg-surface2 hover:text-fg"><X size={16} /></button>
          </div>
        )}
        <div className={`flex flex-wrap items-center gap-1.5 text-xs ${compact ? 'w-full' : ''}`} aria-live="polite">
          <span className={`office-stat ${working ? 'is-on' : ''}`}>Работают <b>{working}</b></span>
          <span className={`office-stat ${waiting ? 'is-warn' : ''}`}>Ждут вас <b>{waiting}</b></span>
          <span className="office-stat">Субагенты <b>{subs}</b></span>
          <button type="button" onClick={() => { setDemo(!demo); setSelected(null); setFilter(null) }}
            className={`office-demo ${demo ? 'is-on' : ''}`} aria-pressed={demo}>
            {demo ? <Square size={12} /> : <Play size={12} />} {demo ? 'Выйти из демо' : 'Демо'}
          </button>
        </div>
      </header>

      {accountList.length > 1 && (
        <div className={`flex shrink-0 gap-1.5 overflow-x-auto pb-2 ${pad}`} role="group" aria-label="Фильтр по аккаунту">
          <button type="button" onClick={() => setFilter(null)} className={`office-filter ${!filter ? 'is-on' : ''}`}>Все аккаунты</button>
          {accountList.map((a) => (
            <button key={a.id} type="button" onClick={() => setFilter(filter === a.id ? null : a.id)} className={`office-filter ${filter === a.id ? 'is-on' : ''}`}>
              <i style={{ background: accountColor(a.id) }} /> {accountLabel(a)}
            </button>
          ))}
        </div>
      )}

      <div className={`grid min-h-0 grid-cols-[minmax(0,1fr)] gap-4 pb-6 ${pad} ${compact ? '' : '2xl:grid-cols-[minmax(0,1fr)_360px]'}`}>
        <section className="min-w-0 space-y-3" aria-label="Карта офиса">
          <OfficeMap entities={entities} selected={selected} onSelect={pick} demo={demo} />
          {chosen && <Spotlight agent={chosen} names={names} t={t} onClose={() => setSelected(null)} />}
          {!demo && office.loaded && !source.length && (
            <p className="text-sm text-muted">
              В офисе пока пусто: агенты появляются, когда работают в любом чате. Нажмите «Демо», чтобы посмотреть, как это выглядит.
            </p>
          )}
          <div className={`grid gap-2 ${compact ? 'grid-cols-[repeat(auto-fill,minmax(200px,1fr))]' : 'sm:grid-cols-2 lg:grid-cols-4'}`}>
            {accountList.filter((a) => !filter || a.id === filter).map((a) => (
              <AccountCard key={a.id} account={a} demo={demo} agents={source.filter((x) => x.account === a.id)} />
            ))}
          </div>
        </section>

        <aside className={`grid min-w-0 grid-cols-[minmax(0,1fr)] content-start gap-4 ${compact ? '' : 'lg:grid-cols-2 2xl:grid-cols-1'}`}>
          <section aria-label="Команда">
            <h2 className="mb-1.5 text-xs font-semibold tracking-wide text-faint uppercase">Команда · {agents.length}</h2>
            {agents.length ? (
              <ul className="space-y-1">
                {agents.map((a) => (
                  <AgentRow key={a.sid} agent={a} names={names} selected={selected === a.sid} onSelect={pick} t={t} />
                ))}
              </ul>
            ) : <p className="px-1 text-xs text-faint">Никого нет на месте.</p>}
          </section>
          <section aria-label="Лента событий">
            <h2 className="mb-1.5 text-xs font-semibold tracking-wide text-faint uppercase">Лента событий</h2>
            <Feed feed={filter ? feed.filter((e) => e.account === filter) : feed} names={names} onSelect={pick} />
          </section>
        </aside>
      </div>
    </div>
  )
}
