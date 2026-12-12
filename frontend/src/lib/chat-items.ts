import type { Item } from '../types'

type Tool = Extract<Item, { kind: 'tool' }>
type Thinking = Extract<Item, { kind: 'thinking' }>
export type GroupStep = Thinking | Tool
export type ChatEntry = Item | { kind: 'tools'; id: string; items: GroupStep[] }

const DELEGATE = new Set(['Agent', 'Task'])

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
    if (item.kind === 'thinking' || (item.kind === 'tool' && !DELEGATE.has(item.name))) {
      run.push(item)
      continue
    }
    // поручения субагентам — отдельными карточками: у них своя лента и статус
    flush()
    entries.push(item)
  }
  flush()
  return entries
}
