import type { Item } from '../types'
import { SEND_FILES } from './sent-files'

type Tool = Extract<Item, { kind: 'tool' }>
type Thinking = Extract<Item, { kind: 'thinking' }>
export type GroupStep = Thinking | Tool
export type ChatEntry = Item | { kind: 'tools'; id: string; items: GroupStep[] }

// Поручения субагентам — отдельными карточками: у них своя лента и статус.
// Присланные агентом файлы — часть ответа, их не прячем в свёрнутые действия.
const STANDALONE = new Set(['Agent', 'Task', SEND_FILES])

// Группируем до пагинации: всё между видимыми ответами (размышления и действия)
// сворачивается в один блок с хронологией внутри.
export function groupChatItems(items: Item[]): ChatEntry[] {
  const entries: ChatEntry[] = []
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
      run.push(item)
      continue
    }
    flush()
    entries.push(item)
  }
  flush()
  return entries
}
