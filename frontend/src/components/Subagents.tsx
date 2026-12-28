import { ArrowLeft, Bot, ChevronRight, Clock, Download, ListTree, Loader2, Square, Terminal, Timer, X, type LucideIcon } from '../lib/icons'
import { useEffect, useMemo, useState } from 'react'
import { ACTIVE, focusAgent, isActive, KIND_LABEL, loadAgentFeed, STATUS_LABEL, stopAgent, useAgentFeed, useAgents, useSessionAgents, useToolAgent } from '../agents'
import { ChatContext } from '../lib/chat-context'
import { duration, plural, tokens, when } from '../lib/format'
import { downloadFile } from '../lib/files'
import { isPastCard } from '../lib/team-tools'
import { openSessionAgent, toast, toggleTool, useStore } from '../store'
import type { AgentNode, AgentNodeStatus, Item } from '../types'
import { ItemView } from './Items'
import { CopyButton, Markdown } from './Markdown'
import { Todos } from './ToolCard'

type Tool = Extract<Item, { kind: 'tool' }>

const KIND_ICON: Record<AgentNode['kind'], LucideIcon> = { agent: Bot, shell: Terminal, cron: Clock }
const STATUS_COLOR: Record<AgentNode['status'], string> = {
  pending: 'text-muted', running: 'text-accent', waiting: 'text-warn', scheduled: 'text-info',
  completed: 'text-ok', failed: 'text-bad', stopped: 'text-faint',
}

function useNow(active: boolean) {
  const [, tick] = useState(0)
  useEffect(() => {
    if (!active) return
    const t = setInterval(() => tick((n) => n + 1), 1000)
    return () => clearInterval(t)
  }, [active])
  return Date.now() / 1000
}

function spent(node: AgentNode, now: number): number | null {
  // пока работает — живые часы; после — время из итога CLI или по отметкам начала и конца
  if (node.started && isActive(node)) return (now - node.started) * 1000
  if (node.usage?.duration_ms && !isActive(node)) return node.usage.duration_ms
  if (!node.started) return null
  return ((node.ended || node.started) - node.started) * 1000
}

function engineName(node: AgentNode) {
  if (node.engine === 'api') return node.account_name || 'API'
  return node.engine === 'codex' ? 'Codex' : 'Claude'
}

/** Значки: фон, модель, токены, вызовы, время. past — без расхода: он уже от другого поручения. */
function Facts({ node, now, past = false }: { node: AgentNode; now: number; past?: boolean }) {
  const ms = past ? null : spent(node, now)
  const total = past ? null : node.usage?.total_tokens
  const tools = past ? null : node.usage?.tool_uses
  return (
    <span className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-faint">
      {node.background && node.kind === 'agent' && <span className="rounded-sm bg-surface2 px-1.5 text-muted">фон</span>}
      {node.role && <span className="rounded-sm bg-surface2 px-1.5 text-muted">{node.role}</span>}
      {node.account_name && <span>{node.account_name}</span>}
      {node.model && <span className="font-mono">{node.model}</span>}
      {!!total && <span title="Токены субагента">{tokens(total)} ток.</span>}
      {!!tools && <span>{tools} {plural(tools, 'вызов', 'вызова', 'вызовов')}</span>}
      {node.kind === 'cron' && node.due ? <span>{when(node.due)}</span> : ms !== null && ms > 0 && <span className="inline-flex items-center gap-0.5"><Timer size={10} />{duration(ms)}</span>}
    </span>
  )
}

export function StopAgentButton({ node, sid, small = false }: { node: AgentNode; sid: string; small?: boolean }) {
  const [busy, setBusy] = useState(false)
  if (!node.can_stop || !(isActive(node) || node.status === 'scheduled')) return null
  const run = async (e: React.MouseEvent) => {
    e.stopPropagation()
    setBusy(true)
    try {
      await stopAgent(sid, node.id)
    } catch (err) {
      toast((err as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <button type="button" onClick={run} disabled={busy} title="Остановить только этого исполнителя"
      className={`inline-flex shrink-0 items-center gap-1 rounded-md border border-line ${small ? 'px-1.5 py-0.5' : 'px-2 py-1'} text-[11px] text-muted hover:border-bad/50 hover:text-bad disabled:opacity-50`}>
      {busy ? <Loader2 size={11} className="animate-spin" /> : <Square size={10} />} Стоп
    </button>
  )
}

function StatusIcon({ node }: { node: Pick<AgentNode, 'kind' | 'status'> }) {
  const Icon = KIND_ICON[node.kind]
  return (
    <span className={`relative mt-[1px] shrink-0 ${STATUS_COLOR[node.status]}`} title={STATUS_LABEL[node.status]}>
      <Icon size={15} />
      {ACTIVE.includes(node.status) && <span className="absolute -top-0.5 -right-0.5 h-1.5 w-1.5 animate-pulse rounded-full bg-current" />}
    </span>
  )
}

/** Лента субагента: его сообщения, размышления и вызовы инструментов. */
export function AgentFeed({ sid, node, cwd }: { sid: string; node: AgentNode; cwd: string | null }) {
  const feed = useAgentFeed(sid, node.id)
  useEffect(() => {
    loadAgentFeed(sid, node.id)
  }, [sid, node.id])
  // Codex в режиме exec: лента дочернего треда берётся из файла — обновляем, пока он работает
  // (у делегированных и поручений оркестратора лента приходит сама)
  useEffect(() => {
    if (!isActive(node) || node.engine !== 'codex' || node.source === 'delegation' || node.source === 'team') return
    const t = setInterval(() => loadAgentFeed(sid, node.id, true), 4000)
    return () => clearInterval(t)
  }, [sid, node.id, node.status, node.engine, node.source])
  const waiting = useMemo(() => new Set<string>(), [])
  const place = useMemo(() => ({ sid, cwd }), [sid, cwd])
  if (!feed || (feed.loading && !feed.items.length)) return <div className="flex items-center gap-2 py-2 text-xs text-faint"><Loader2 size={12} className="animate-spin" /> Загружаю ленту…</div>
  if (feed.error) return <div className="py-2 text-xs text-bad">{feed.error}</div>
  if (!feed.items.length) {
    return <div className="py-2 text-xs text-faint">{isActive(node) ? 'Субагент ещё ничего не написал…' : 'Ленты нет: движок её не сохранил'}</div>
  }
  return (
    <ChatContext value={place}>
      <div className="space-y-3">
        {feed.items.map((it) => <ItemView key={it.id} item={it} sid={sid} cwd={cwd} waiting={waiting} />)}
        {isActive(node) && <div className="shimmer text-xs">{node.action || 'Работает'}…</div>}
      </div>
    </ChatContext>
  )
}

function Section({ title, children, defaultOpen = false, extra }: { title: string; children: React.ReactNode; defaultOpen?: boolean; extra?: React.ReactNode }) {
  const [open, setOpen] = useState(defaultOpen)
  return (
    <div>
      <div className="flex items-center gap-1">
        <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}
          className="flex min-h-7 items-center gap-1 rounded-sm text-xs text-muted hover:text-fg">
          <ChevronRight size={13} className={`transition-transform ${open ? 'rotate-90' : ''}`} />{title}
        </button>
        {extra}
      </div>
      {open && <div className="mt-1 pl-4">{children}</div>}
    </div>
  )
}

function TextBlock({ text }: { text: string }) {
  return (
    <div className="group relative max-h-80 overflow-auto rounded-md border border-line/60 bg-surface/60 p-3 text-sm">
      <Markdown text={text} />
      <CopyButton text={text} className="absolute top-1.5 right-1.5 opacity-0 group-hover:opacity-100 pointer-coarse:opacity-100" />
    </div>
  )
}

/** Итог субагента Claude без служебной обёртки CLI (как clean_report в claude_agents.py). */
export function cleanReport(text: string | null | undefined): string {
  if (!text) return ''
  let t = text.replace(/<tools-used-before-summary>[\s\S]*?<\/tools-used-before-summary>\s*/g, '')
  const at = t.indexOf('The report follows:')
  if (at >= 0) t = t.slice(at + 'The report follows:'.length)
  t = t.replace(/\s*(?:agentId:\s*[0-9a-z]+\s*\([\s\S]*?\)\s*)?(?:<usage>[\s\S]*?<\/usage>\s*)?$/, '')
  return t.trim()
}

/** Карточка вызова Agent/Task (Claude) или spawn_agent (Codex) в ленте чата. */
export function SubagentCard({ item, status }: {
  item: Pick<Tool, 'id' | 'name' | 'input' | 'result'>
  /** Исход поручения оркестратора по ответу assign. */
  status?: AgentNodeStatus | null
}) {
  const sid = useStore((s) => s.current)
  const cwd = useStore((s) => (sid ? s.views[sid]?.cwd ?? null : null))
  const node = useToolAgent(sid, item.id, item.input?.thread)
  // исполнитель мог уже получить другое поручение: тогда ход и итог берём из самой карточки
  const past = isPastCard(node, item.input?.prompt)
  const live = past ? undefined : node
  const state = live?.status ?? status
  const active = live ? isActive(live) : !past && !status && !item.result
  const now = useNow(active)
  const [open, setOpen] = useState(false)
  const name = node?.name || item.input?.subagent_type || 'субагент'
  const description = live?.description || item.input?.description || ''
  const prompt = live?.prompt || item.input?.prompt
  // итог из узла уже очищен от служебной обёртки CLI; сырой результат — если узла нет
  const result = live?.summary || (live && active ? '' : cleanReport(item.result?.text)) || ''
  const failed = state ? state === 'failed' : !past && !!item.result?.is_error
  // у субагента Codex описание — техническое имя; у поручения оркестратора — обычное название
  const codexThread = node?.engine === 'codex' && node.source !== 'team'
  return (
    <div className="rounded-lg border border-line/70 bg-surface/40">
      <div className="flex items-start gap-2 px-3 py-2">
        {state ? <StatusIcon node={{ kind: node?.kind ?? 'agent', status: state }} />
          : <Bot size={15} className={`mt-[1px] shrink-0 ${past ? 'text-faint' : active ? 'text-accent' : failed ? 'text-bad' : 'text-ok'}`} />}
        <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} className="min-w-0 flex-1 text-left">
          <div className="flex flex-wrap items-baseline gap-x-1.5 text-[13px]">
            <span className="font-semibold text-fg">{name}</span>
            {codexThread && node.description && node.description !== name && <span className="font-mono text-[11px] text-faint">{node.description}</span>}
            {description && !codexThread && <span className="text-muted">· {description}</span>}
            <span className={`text-[11px] ${state ? STATUS_COLOR[state] : 'text-faint'}`}>{state ? STATUS_LABEL[state] : past ? '' : active ? 'работает' : failed ? 'ошибка' : 'готово'}</span>
          </div>
          {node && <Facts node={node} now={now} past={past} />}
          {live && active && live.action && (
            <div className="mt-0.5 truncate text-xs text-muted"><span className="shimmer">{live.action}</span>{live.detail && <span className="font-mono text-faint"> · {live.detail}</span>}</div>
          )}
        </button>
        {live && sid && <StopAgentButton node={live} sid={sid} small />}
        <button type="button" onClick={() => setOpen(!open)} title={open ? 'Свернуть' : 'Показать ленту субагента'}
          className="shrink-0 rounded-sm p-1 text-faint hover:bg-surface2 hover:text-fg">
          <ChevronRight size={14} className={`transition-transform ${open ? 'rotate-90' : ''}`} />
        </button>
      </div>
      {open && (
        <div className="space-y-2 border-t border-line/60 px-3 py-2">
          {prompt && <Section title="Задача"><TextBlock text={prompt} /></Section>}
          {node && sid ? (
            <Section title={`Лента субагента${node.items ? ` · ${node.items}` : ''}`} defaultOpen
              extra={<button type="button" className="ml-auto text-[11px] text-faint hover:text-fg" onClick={() => openSessionAgent(sid, node.id)}>в панели</button>}>
              <div className="max-h-[min(36rem,65dvh)] overflow-auto overscroll-contain border-l border-line pl-3">
                <AgentFeed sid={sid} node={node} cwd={cwd} />
              </div>
            </Section>
          ) : (
            <div className="text-xs text-faint">Ленты нет: субагент запущен до появления этой функции.</div>
          )}
        </div>
      )}
      {result && (
        <div className="border-t border-line/60 px-3 py-2">
          <Section title={failed ? 'Ошибка' : 'Итог'} defaultOpen={!open && result.length < 1500}><TextBlock text={result} /></Section>
        </div>
      )}
    </div>
  )
}

// ---------- панель «Задачи сессии» ----------

function Row({ node, sid, depth, onOpen, now }: { node: AgentNode; sid: string; depth: number; onOpen: (id: string) => void; now: number }) {
  return (
    <div className="flex items-start gap-2 rounded-md px-2 py-1.5 hover:bg-surface2" style={{ paddingLeft: 8 + depth * 16 }}>
      <StatusIcon node={node} />
      <button type="button" onClick={() => onOpen(node.id)} className="min-w-0 flex-1 text-left">
        <div className="flex flex-wrap items-baseline gap-x-1.5 text-[13px]">
          <span className="font-medium text-fg">{node.name}</span>
          <span className="text-[11px] text-faint">{engineName(node)} · {KIND_LABEL[node.kind].toLowerCase()}</span>
          <span className={`text-[11px] ${STATUS_COLOR[node.status]}`}>{STATUS_LABEL[node.status]}</span>
        </div>
        {node.description && <div className="line-clamp-2 text-xs text-muted">{node.description}</div>}
        {isActive(node) && node.action && <div className="truncate text-[11px] text-faint">{node.action}{node.detail ? ` · ${node.detail}` : ''}</div>}
        <Facts node={node} now={now} />
      </button>
      <StopAgentButton node={node} sid={sid} small />
    </div>
  )
}

function Tree({ nodes, sid, onOpen, now }: { nodes: AgentNode[]; sid: string; onOpen: (id: string) => void; now: number }) {
  const ids = new Set(nodes.map((n) => n.id))
  const children = new Map<string, AgentNode[]>()
  const roots: AgentNode[] = []
  for (const n of nodes) {
    if (n.parent && ids.has(n.parent)) children.set(n.parent, [...(children.get(n.parent) || []), n])
    else roots.push(n)
  }
  const render = (n: AgentNode, depth: number): React.ReactNode => (
    <div key={n.id}>
      <Row node={n} sid={sid} depth={depth} onOpen={onOpen} now={now} />
      {(children.get(n.id) || []).map((c) => render(c, depth + 1))}
    </div>
  )
  return <>{roots.map((n) => render(n, 0))}</>
}

function Detail({ sid, node, cwd, onBack }: { sid: string; node: AgentNode; cwd: string | null; onBack: () => void }) {
  const now = useNow(isActive(node))
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex items-start gap-2 border-b border-line px-3 py-2">
        <button type="button" onClick={onBack} title="К списку" className="rounded-sm p-1 text-muted hover:bg-surface2 hover:text-fg"><ArrowLeft size={15} /></button>
        <StatusIcon node={node} />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-baseline gap-x-1.5 text-sm">
            <span className="font-semibold">{node.name}</span>
            <span className={`text-xs ${STATUS_COLOR[node.status]}`}>{STATUS_LABEL[node.status]}</span>
          </div>
          {node.description && <div className="text-xs text-muted">{node.description}</div>}
          <Facts node={node} now={now} />
        </div>
        <StopAgentButton node={node} sid={sid} />
      </div>
      <div className="min-h-0 flex-1 space-y-3 overflow-auto px-3 py-3">
        {node.prompt && <Section title="Задача"><TextBlock text={node.prompt} /></Section>}
        {node.summary && <Section title={node.status === 'failed' ? 'Ошибка' : 'Итог'} defaultOpen><TextBlock text={node.summary} /></Section>}
        {node.patch_path && (
          <button type="button" onClick={() => downloadFile(node.patch_path!).catch((e) => toast(e.message))}
            className="inline-flex items-center gap-1.5 rounded-md border border-line px-2.5 py-1.5 text-xs text-muted hover:bg-surface2 hover:text-fg">
            <Download size={14} /> Скачать патч
          </button>
        )}
        {node.kind === 'agent' && <AgentFeed sid={sid} node={node} cwd={cwd} />}
        {node.kind !== 'agent' && !node.summary && <div className="text-xs text-faint">{node.kind === 'shell' ? 'Вывод команды увидит агент, когда она закончится.' : 'Агент сам продолжит работу в назначенное время.'}</div>}
      </div>
    </div>
  )
}

export function AgentsPanel({ onClose }: { onClose: () => void }) {
  const sid = useStore((s) => s.current)
  const view = useStore((s) => (sid ? s.views[sid] : undefined))
  const nodes = useSessionAgents(sid)
  const focus = useAgents((s) => s.focus)
  const [showDone, setShowDone] = useState(false)
  const openId = focus?.sid === sid ? focus.id : null
  const setOpenId = (id: string | null) => { if (sid) focusAgent(sid, id) }
  const active = nodes.filter((n) => isActive(n))
  const scheduled = nodes.filter((n) => n.status === 'scheduled')
  const done = nodes.filter((n) => !isActive(n) && n.status !== 'scheduled')
  const now = useNow(active.length > 0)
  const todos = useMemo(() => {
    const items = view?.items || []
    for (let i = items.length - 1; i >= 0; i--) {
      const it = items[i]
      if (it.kind === 'tool' && it.name === 'TodoWrite') return (it.input.todos || []) as any[]
    }
    return null
  }, [view?.items])
  const opened = openId ? nodes.find((n) => n.id === openId) : undefined

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex items-center gap-2 border-b border-line px-3 py-2">
        <ListTree size={16} className="text-muted" />
        <div className="min-w-0 flex-1">
          <div className="text-sm font-medium">Задачи сессии</div>
          <div className="text-[11px] text-faint">Субагенты, фоновые команды и пробуждения{active.length ? ` · работают ${active.length}` : ''}</div>
        </div>
        <button type="button" onClick={onClose} title="Закрыть" className="rounded-sm p-1 text-muted hover:bg-surface2 hover:text-fg"><X size={16} /></button>
      </div>
      {!sid ? (
        <div className="p-4 text-sm text-faint">Откройте чат — здесь появится всё, что агент запустил для задачи.</div>
      ) : opened ? (
        <Detail sid={sid} node={opened} cwd={view?.cwd ?? null} onBack={() => setOpenId(null)} />
      ) : (
        <div className="min-h-0 flex-1 space-y-4 overflow-auto px-2 py-3">
          {todos && todos.length > 0 && (
            <div className="px-2">
              <div className="mb-1 text-xs font-medium text-faint">План · {todos.filter((t) => t.status === 'completed').length}/{todos.length}</div>
              <Todos todos={todos} />
            </div>
          )}
          {active.length > 0 && (
            <div>
              <div className="mb-1 px-2 text-xs font-medium text-faint">Работают · {active.length}</div>
              <Tree nodes={active} sid={sid} onOpen={setOpenId} now={now} />
            </div>
          )}
          {scheduled.length > 0 && (
            <div>
              <div className="mb-1 px-2 text-xs font-medium text-faint">Запланировано · {scheduled.length}</div>
              <Tree nodes={scheduled} sid={sid} onOpen={setOpenId} now={now} />
            </div>
          )}
          {done.length > 0 && (
            <div>
              <button type="button" onClick={() => setShowDone(!showDone)} className="mb-1 flex items-center gap-1 px-2 text-xs font-medium text-faint hover:text-muted">
                <ChevronRight size={12} className={`transition-transform ${showDone || !active.length ? 'rotate-90' : ''}`} />Завершены · {done.length}
              </button>
              {(showDone || !active.length) && <Tree nodes={done} sid={sid} onOpen={setOpenId} now={now} />}
            </div>
          )}
          {!nodes.length && !todos?.length && (
            <div className="px-3 text-sm text-faint">
              В этом чате агент пока ничего не запускал. Когда Claude или Codex поручит часть работы субагенту, запустит команду в фоне
              или назначит себе пробуждение — это появится здесь, с живой лентой и кнопкой остановки.
            </div>
          )}
        </div>
      )}
    </div>
  )
}

/** Полоска над полем ввода: кто сейчас работает помимо основного агента. */
export function AgentsStrip({ sid }: { sid: string }) {
  const nodes = useSessionAgents(sid)
  const active = nodes.filter(isActive)
  const scheduled = nodes.filter((n) => n.status === 'scheduled')
  if (!active.length && !scheduled.length) return null
  const agents = active.filter((n) => n.kind === 'agent').length
  const shells = active.filter((n) => n.kind === 'shell').length
  const parts = [
    agents && `${agents} ${plural(agents, 'субагент', 'субагента', 'субагентов')}`,
    shells && `${shells} ${plural(shells, 'фоновая команда', 'фоновые команды', 'фоновых команд')}`,
    scheduled.length && `${scheduled.length} ${plural(scheduled.length, 'пробуждение', 'пробуждения', 'пробуждений')}`,
  ].filter(Boolean)
  return (
    <div className="mx-auto mb-1 layout-content px-3 md:px-6">
      <button type="button" onClick={() => toggleTool('agents')}
        className="flex w-full items-center gap-2 rounded-xl border border-line bg-surface/80 px-3 py-1.5 text-left text-xs text-muted backdrop-blur hover:text-fg">
        <ListTree size={14} className={active.length ? 'text-accent' : ''} />
        <span className="min-w-0 truncate">{active.length ? 'Работают: ' : ''}{parts.join(' · ')}</span>
        {active[0]?.action && <span className="min-w-0 truncate text-faint">· {active[0].name}: {active[0].action}</span>}
        <ChevronRight size={13} className="ml-auto shrink-0" />
      </button>
    </div>
  )
}
