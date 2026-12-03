/**
 * Исполнители сессий: субагенты Claude и Codex, фоновые команды, пробуждения.
 * Бэкенд (agents.py) присылает узлы сообщениями `agents` и строки лент субагентов — `agent_item`.
 * Ленты грузятся по требованию (раскрыли карточку или открыли в панели), дальше дополняются вживую.
 */
import { useMemo } from 'react'
import { create } from 'zustand'
import { api } from './api'
import type { AgentNode, Item } from './types'

type Feed = { items: Item[]; loaded: boolean; loading: boolean; error: string | null }
type State = {
  nodes: Record<string, Record<string, AgentNode>> // sid чата → id узла → узел
  feeds: Record<string, Feed> // `${sid}|${id}` → лента
  focus: { sid: string; id: string } | null // выбранный исполнитель в панели «Задачи»
}

export const useAgents = create<State>(() => ({ nodes: {}, feeds: {}, focus: null }))
const set = useAgents.setState
const get = useAgents.getState
const feedKey = (sid: string, id: string) => `${sid}|${id}`
const buffered: Record<string, any[]> = {}

export const ACTIVE: AgentNode['status'][] = ['pending', 'running', 'waiting']
export const isActive = (n: AgentNode) => ACTIVE.includes(n.status)

function applyItem(items: Item[], m: any): Item[] {
  if (m.op === 'add') {
    const i = items.findIndex((x) => x.id === m.item.id)
    return i >= 0 ? items.map((x, j) => (j === i ? ({ ...x, ...m.item } as Item) : x)) : [...items, m.item]
  }
  if (m.op === 'patch') return items.map((x) => (x.id === m.id ? ({ ...x, ...m.set } as Item) : x))
  return items
}

/** Сообщения WebSocket `agents` и `agent_item`. */
export function handleAgentsMessage(m: any) {
  if (m.type === 'agents') {
    const prev = m.replace ? {} : get().nodes[m.sid] || {}
    const next: Record<string, AgentNode> = { ...prev }
    for (const n of (m.nodes || []) as AgentNode[]) next[n.id] = n
    for (const id of (m.removed || []) as string[]) delete next[id]
    set({ nodes: { ...get().nodes, [m.sid]: next } })
    return
  }
  if (m.type === 'agent_item') {
    const key = feedKey(m.sid, m.agent)
    const feed = get().feeds[key]
    if (!feed) return // ленту ещё не открывали: загрузится целиком с сервера
    if (feed.loading) {
      ;(buffered[key] ||= []).push(m)
      return
    }
    set({ feeds: { ...get().feeds, [key]: { ...feed, items: applyItem(feed.items, m) } } })
  }
}

export async function loadAgentFeed(sid: string, id: string, force = false) {
  const key = feedKey(sid, id)
  const old = get().feeds[key]
  if (old && (old.loading || (old.loaded && !force))) return
  buffered[key] = []
  set({ feeds: { ...get().feeds, [key]: { items: old?.items || [], loaded: old?.loaded || false, loading: true, error: null } } })
  try {
    const data = await api<{ items: Item[]; agent: AgentNode }>(`/api/sessions/${encodeURIComponent(sid)}/agents/${encodeURIComponent(id)}/items`)
    let items = data.items
    for (const m of buffered[key] || []) items = applyItem(items, m)
    set({ feeds: { ...get().feeds, [key]: { items, loaded: true, loading: false, error: null } } })
    if (data.agent) handleAgentsMessage({ type: 'agents', sid, nodes: [data.agent] })
  } catch (e) {
    set({ feeds: { ...get().feeds, [key]: { items: old?.items || [], loaded: false, loading: false, error: (e as Error).message } } })
  } finally {
    delete buffered[key]
  }
}

export async function stopAgent(sid: string, id: string) {
  await api(`/api/sessions/${encodeURIComponent(sid)}/agents/${encodeURIComponent(id)}/stop`, { method: 'POST' })
}

export async function listSessionAgents(sid: string, signal: AbortSignal) {
  const { nodes } = await api<{ nodes: AgentNode[] }>(`/api/sessions/${encodeURIComponent(sid)}/agents`, { signal })
  return nodes.filter((node) => node.kind === 'agent')
}

export function focusAgent(sid: string, id: string | null) {
  set({ focus: id ? { sid, id } : null })
}

/** Карточка вызова в ленте чата → узел. В общем чате id карточки — `<сессия>:<ход>:<id вызова>`. */
export function nodeForTool(nodes: Record<string, AgentNode> | undefined, itemId: string): AgentNode | undefined {
  if (!nodes) return undefined
  const direct = nodes[itemId]
  if (direct) return direct
  for (const n of Object.values(nodes)) {
    const tid = n.tool_use_id
    if (tid && (tid === itemId || itemId.endsWith(`:${tid}`) || tid.endsWith(`:${itemId}`))) return n
  }
  return undefined
}

export function useToolAgent(sid: string | null, itemId: string, thread?: string): AgentNode | undefined {
  const nodes = useAgents((s) => (sid ? s.nodes[sid] : undefined))
  return useMemo(() => (thread && nodes?.[thread]) || nodeForTool(nodes, itemId), [nodes, itemId, thread])
}

const ORDER: Record<AgentNode['status'], number> = { waiting: 0, running: 1, pending: 2, scheduled: 3, failed: 4, stopped: 5, completed: 6 }

export function useSessionAgents(sid: string | null): AgentNode[] {
  const nodes = useAgents((s) => (sid ? s.nodes[sid] : undefined))
  return useMemo(() => Object.values(nodes || {}).sort((a, b) =>
    ORDER[a.status] - ORDER[b.status] || (b.started || 0) - (a.started || 0)), [nodes])
}

export function useAgentFeed(sid: string | null, id: string | null): Feed | undefined {
  return useAgents((s) => (sid && id ? s.feeds[feedKey(sid, id)] : undefined))
}

/** Узел по id субагента (для запросов разрешения от субагента). */
export function findByAgentId(nodes: Record<string, AgentNode> | undefined, agentId: string | null | undefined) {
  if (!nodes || !agentId) return undefined
  return Object.values(nodes).find((n) => n.agent_id === agentId || n.task_id === agentId || n.id === agentId)
}

export const KIND_LABEL: Record<AgentNode['kind'], string> = { agent: 'Субагент', shell: 'Фоновая команда', cron: 'Пробуждение' }
export const STATUS_LABEL: Record<AgentNode['status'], string> = {
  pending: 'запускается', running: 'работает', waiting: 'ждёт', completed: 'готово',
  failed: 'ошибка', stopped: 'остановлен', scheduled: 'запланировано',
}
