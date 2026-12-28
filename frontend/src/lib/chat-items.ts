import type { AgentEngine, Item } from '../types'
import { SEND_FILES } from './sent-files.ts'
import { ASSIGN_TOOLS } from './team-tools.ts'

type Tool = Extract<Item, { kind: 'tool' }>
type Thinking = Extract<Item, { kind: 'thinking' }>
export type GroupStep = Thinking | Tool
export type ChatItem = Item & { scheduled?: boolean }
export type ScheduledRun = {
  prompt?: Extract<ChatItem, { kind: 'user' }>
  steps: GroupStep[]
  answer: Extract<Item, { kind: 'text' }>
  result?: Extract<Item, { kind: 'result' }>
}
export type ChatEntry =
  | ChatItem
  | { kind: 'tools'; id: string; items: GroupStep[] }
  | { kind: 'checks'; id: string; automation: string; runs: ScheduledRun[] }

// Поручения субагентам — отдельными карточками: у них своя лента и статус.
// Присланные агентом файлы — часть ответа, их не прячем в свёрнутые действия.
const STANDALONE = new Set(['Agent', 'Task', SEND_FILES, ...ASSIGN_TOOLS])

// Форматируем только целый ответ Codex. В старых сохранённых чатах он тоже лежит
// как обычный текст. Внутри message возможны Markdown и неэкранированные < и &.
function heartbeat(text: string) {
  if (!text.trimStart().startsWith('<heartbeat>')) return null
  const match = /^\s*<heartbeat>\s*<automation_id>\s*([^<>\s]+)\s*<\/automation_id>\s*<decision>\s*(DONT_NOTIFY|NOTIFY)\s*<\/decision>\s*<message>([\s\S]*)<\/message>\s*<\/heartbeat>\s*$/.exec(text)
  if (!match || match[3].includes('</heartbeat>')) return null
  const body = match[3].trim()
  const message = body.startsWith('<![CDATA[') && body.endsWith(']]>') ? body.slice(9, -3) : body
  return { automation: match[1], quiet: match[2] === 'DONT_NOTIFY', message }
}

// Группируем до пагинации: всё между видимыми ответами (размышления и действия)
// сворачивается в один блок с хронологией внутри.
export function groupChatItems(items: Item[], engine?: AgentEngine): ChatEntry[] {
  const entries: ChatEntry[] = []
  let lastUser = -1
  let run: GroupStep[] = []
  const flush = () => {
    if (!run.length) return
    // одни размышления без действий показываем как раньше, отдельными элементами
    if (run.some(step => step.kind === 'tool')) entries.push({ kind: 'tools', id: run[0].id, items: run })
    else entries.push(...run)
    run = []
  }
  for (const item of items) {
    // пустые нестримящиеся размышления и тексты не показываются и не рвут группу
    if ((item.kind === 'thinking' || item.kind === 'text') && !item.streaming && !item.text.trim()) continue
    if (item.kind === 'thinking' || (item.kind === 'tool' && !STANDALONE.has(item.name))) {
      if (run.length && run[0].turnId !== item.turnId) flush()
      run.push(item)
      continue
    }
    if (item.kind === 'text' && !item.streaming && !item.cancelled && (item.engine ?? engine) === 'codex') {
      const check = heartbeat(item.text)
      if (check) {
        const answer = { ...item, text: check.message }
        // Ошибки и незавершённые действия оставляем видимыми в основной ленте.
        if (run.some(step => step.turnId !== item.turnId || step.streaming || step.cancelled ||
          (step.engine ?? engine) !== 'codex' || (step.kind === 'tool' && (!step.result || step.result.is_error)))) flush()
        // Между заданием и ответом могут быть комментарии. Помечаем задание
        // только по совпадению хода, а сворачиваем лишь вместе с соседним ответом.
        const user = entries[lastUser]
        const prompt = user?.kind === 'user' && item.turnId && user.turnId === item.turnId &&
          (user.engine ?? engine) === 'codex' && !user.pending && !user.cancelled
          ? { ...user, scheduled: true } : undefined
        const foldPrompt = check.quiet && prompt && !prompt.images && !prompt.media?.length && lastUser === entries.length - 1
        if (foldPrompt) entries.pop()
        else if (prompt) entries[lastUser] = prompt
        lastUser = -1
        if (check.quiet) {
          const entry = entries.at(-1)
          const current = { prompt: foldPrompt ? prompt : undefined, steps: run, answer }
          if (entry?.kind === 'checks' && entry.automation === check.automation) entry.runs.push(current)
          else entries.push({ kind: 'checks', id: item.id, automation: check.automation, runs: [current] })
          run = []
        } else {
          flush()
          entries.push({ ...answer, scheduled: !prompt })
        }
        continue
      }
    }
    // У веб-копий после ответа ещё есть строка с длительностью и токенами.
    if (item.kind === 'result' && !item.is_error && !item.errors?.length && item.subtype === 'success' && !run.length) {
      const prev = entries.at(-1)
      const last = prev?.kind === 'checks' ? prev.runs.at(-1) : undefined
      if (last && !last.result && (item.engine ?? engine) === 'codex' && item.turnId === last.answer.turnId) {
        last.result = item
        continue
      }
    }
    flush()
    if (item.kind === 'user') lastUser = entries.length
    entries.push(item)
  }
  flush()
  return entries
}
