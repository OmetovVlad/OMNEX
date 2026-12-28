import type { AgentNode, ToolResult } from '../types'

/** Инструменты ведущего в режиме оркестратора: у Claude и Codex они приходят через MCP, у API — под короткими именами. */
export const ASSIGN_TOOLS = new Set(['mcp__webapp_team__assign', 'Assign'])
export const WAIT_TOOLS = new Set(['mcp__webapp_team__wait', 'Wait'])

export type TeamResult = { id?: string; worker?: string; title?: string; status?: string; report?: string }

/** Сервер обрезает задачу узла до 8000 символов, поэтому сравниваем начало. */
export const promptHead = (text: unknown) => (typeof text === 'string' ? text.trim().slice(0, 7900) : '')

/** Ответ assign; null — ещё нет или не разобрать (например, обрезан в истории). */
export function parseTeam(result: ToolResult | null): { results?: (TeamResult | null)[]; error?: string } | null {
  if (!result) return null
  try {
    const data = JSON.parse(result.text)
    return { results: Array.isArray(data?.results) ? data.results : undefined, error: data?.error }
  } catch {
    return null
  }
}

/** «Стоп» у ведущего Claude: вместо ответа CLI кладёт в результат свой текст об отклонённом вызове. */
export const isInterrupted = (result: ToolResult | null) =>
  !!result?.is_error && result.text.startsWith("The user doesn't want to proceed with this tool use")

/** Исполнитель поручения уже занят другим: у карточки своя задача, а у узла — не она. */
export function isPastCard(node: Pick<AgentNode, 'source' | 'prompt'> | undefined, prompt: unknown): boolean {
  const own = promptHead(prompt)
  return node?.source === 'team' && !!own && promptHead(node.prompt) !== own
}

const ACTIVE = new Set(['pending', 'running', 'waiting'])
const OUTCOMES = ['completed', 'failed', 'stopped'] as const

export type AssignedCard = {
  nodeId?: string; title?: string; worker: string; prompt?: string
  result: ToolResult | null
  /** Исход по самой карточке — когда узла нет или он уже занят другим поручением. */
  status: (typeof OUTCOMES)[number] | null
}

/** Карточки вызова assign; null — показать обычную карточку инструмента. */
export function assignCards(
  call: { input: Record<string, any> | undefined; result: ToolResult | null; cancelled?: boolean },
  nodes: AgentNode[],
): AssignedCard[] | null {
  const interrupted = isInterrupted(call.result)
  const result = interrupted ? null : call.result
  const stopped = interrupted || (!result && !!call.cancelled)
  const data = parseTeam(result)
  const tasks: any[] = Array.isArray(call.input?.tasks) ? call.input.tasks : []
  const results = data?.results
  const count = Math.max(tasks.length, results?.length ?? 0)
  if (!count || data?.error || (result?.is_error && !results)) return null
  // пока ответа нет, узел ищем по тексту задачи: сначала среди работающих, затем самый свежий
  const team = results ? [] : nodes.filter((n) => n.source === 'team')
    .sort((a, b) => Number(ACTIVE.has(b.status)) - Number(ACTIVE.has(a.status)) || (b.started || 0) - (a.started || 0))
  const used = new Set<string>()
  return Array.from({ length: count }, (_, i) => {
    const task = tasks[i]
    const entry = results?.[i]
    const head = promptHead(task?.prompt)
    const found = head ? team.find((n) => !used.has(n.id) && promptHead(n.prompt) === head) : undefined
    if (found) used.add(found.id)
    const status = entry ? OUTCOMES.find((s) => s === entry.status) ?? null : stopped ? 'stopped' : null
    return {
      nodeId: entry?.id || found?.id, title: entry?.title || task?.title,
      worker: entry?.worker || task?.worker || 'исполнитель', prompt: task?.prompt,
      // ответ есть, но не разобран — поручение всё равно закончено
      result: entry ? (status ? { text: entry.report || '', is_error: status !== 'completed' } : null)
        : result ? { text: '', is_error: false } : null,
      status,
    }
  })
}
