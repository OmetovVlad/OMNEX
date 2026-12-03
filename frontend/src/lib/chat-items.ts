import type { Item } from '../types'

type Tool = Extract<Item, { kind: 'tool' }>
export type ChatEntry = Item | { kind: 'tools'; id: string; items: Tool[] }

const DELEGATE = new Set(['Agent', 'Task'])

// Группируем до пагинации: длинная серия действий остаётся одним блоком.
export function groupChatItems(items: Item[]): ChatEntry[] {
  const entries: ChatEntry[] = []
  for (const item of items) {
    const last = entries.at(-1)
    // поручения субагентам — отдельными карточками: у них своя лента и статус
    if (item.kind !== 'tool' || DELEGATE.has(item.name)) entries.push(item)
    else if (last?.kind === 'tools') last.items.push(item)
    else entries.push({ kind: 'tools', id: item.id, items: [item] })
  }
  return entries
}
