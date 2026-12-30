/** Чистые функции слияния данных синхронизации чатов: списки (GET /api/sessions?sync=1)
 *  и снимки истории по WebSocket. Никакого ввода-вывода и состояния — только проверка формы
 *  ответа и слияние; решения о записи в кеш и показе принимает store. Входные данные не
 *  мутируются: все возвращённые значения — новые копии или те же неизменяемые элементы. */
import type { Item, SessionInfo } from '../types'

/** Полный ответ синхронизации списка: первый запрос или промах версии. */
export type SyncSnapshot = { version: string; sessions: SessionInfo[] }
/** Дельта списка: изменённые записи, удалённые id и полный порядок — только при его изменении. */
export type SyncDelta = { version: string; changed: SessionInfo[]; removed: string[]; order?: string[] }
/** Блок cache снимка: подтверждённый префикс клиента, версия базы, версия всей истории и токены разрешений. */
export type SnapshotCache = { baseCount: number; baseVersion: string; version: string; previous: string; tokens: Record<string, string> }

/** Строки списка: каждая запись — объект с строковым id, иначе весь ответ непригоден. */
function validRows(value: unknown): SessionInfo[] | null {
  if (!Array.isArray(value)) return null
  const rows: SessionInfo[] = []
  for (const row of value) {
    if (row === null || typeof row !== 'object' || typeof (row as { id?: unknown }).id !== 'string') return null
    rows.push(row as SessionInfo)
  }
  return rows
}

function stringList(value: unknown): string[] | null {
  if (!Array.isArray(value)) return null
  return value.every((id) => typeof id === 'string') ? (value as string[]) : null
}

/** Полный снимок списка {version, sessions[]}; anything else — null. */
export function parseFullSync(body: unknown): SyncSnapshot | null {
  if (body === null || typeof body !== 'object' || Array.isArray(body)) return null
  const v = body as Record<string, unknown>
  if (typeof v.version !== 'string') return null
  const sessions = validRows(v.sessions)
  return sessions === null ? null : { version: v.version, sessions }
}

/** Дельта {version, changed[], removed[], order?}; кривая или противоречивая дельта — null. */
export function parseDelta(body: unknown): SyncDelta | null {
  if (body === null || typeof body !== 'object' || Array.isArray(body)) return null
  const v = body as Record<string, unknown>
  if (typeof v.version !== 'string' || !('changed' in v) || !('removed' in v)) return null
  const changed = validRows(v.changed)
  const removed = stringList(v.removed)
  if (!changed || !removed) return null
  let order: string[] | undefined
  if ('order' in v && v.order !== undefined) {
    const parsed = stringList(v.order)
    if (!parsed) return null
    order = parsed
  }
  // один и тот же id одновременно изменённым и удалённым быть не может — дельта непригодна
  const gone = new Set(removed)
  if (changed.some((s) => gone.has(s.id))) return null
  return { version: v.version, changed, removed, ...(order ? { order } : {}) }
}

/** Наложение дельты на прежний список: удаления, замены и дополнения changed. Порядок order
 *  обязан покрывать ровно тот же набор id без повторов; неполный или лишний порядок означает
 *  непригодную дельту (null). Список строится за O(n) проходом по карте и порядку. */
export function applyListDelta(prev: SessionInfo[], delta: SyncDelta): SessionInfo[] | null {
  if (!Array.isArray(prev)) return null
  const gone = new Set(delta.removed)
  const merged = new Map<string, SessionInfo>()
  for (const session of prev) if (!gone.has(session.id)) merged.set(session.id, session)
  for (const session of delta.changed) merged.set(session.id, session)
  if (!delta.order) return [...merged.values()]
  if (delta.order.length !== merged.size) return null
  const seen = new Set<string>()
  const out: SessionInfo[] = []
  for (const id of delta.order) {
    const session = merged.get(id)
    if (!session || seen.has(id)) return null
    seen.add(id)
    out.push(session)
  }
  return out
}

/** Проверка блока cache снимка: обязательны baseCount, baseVersion, version, previous; tokens — карта строк. */
export function readSnapshotCache(cache: unknown): SnapshotCache | null {
  if (cache === null || typeof cache !== 'object') return null
  const v = cache as Record<string, unknown>
  if (typeof v.version !== 'string' || typeof v.previous !== 'string') return null
  if (typeof v.baseVersion !== 'string') return null
  if (typeof v.baseCount !== 'number' || !Number.isInteger(v.baseCount) || v.baseCount < 0) return null
  const tokens: Record<string, string> = {}
  if (v.tokens !== null && typeof v.tokens === 'object') {
    for (const [id, token] of Object.entries(v.tokens as Record<string, unknown>)) {
      if (typeof token === 'string' && token) tokens[id] = token
    }
  }
  return { baseCount: v.baseCount, baseVersion: v.baseVersion, version: v.version, previous: v.previous, tokens }
}

/** Склейка суффикса сервера с подтверждённым префиксом неизменной базы. При промахе базы
 *  (baseCount = 0 или база короче подтверждённой) суффикс и есть вся история. */
export function mergeHistoryItems(base: Item[] | null, baseCount: number, suffix: Item[]): Item[] {
  if (baseCount <= 0 || !base || base.length < baseCount) return suffix
  return [...base.slice(0, baseCount), ...suffix]
}

/** Настоящие токены permission пропущенного префикса: в IndexedDB они пусты, снимок
 *  возвращает их по item.id. Элементы без совпадения остаются теми же ссылками. */
export function applyItemTokens(items: Item[], tokens: Record<string, string>): Item[] {
  const entries = Object.entries(tokens ?? {}).filter((entry) => entry[1])
  if (!entries.length) return items
  const known = new Map(entries)
  let changed = false
  const out = items.map((item) => {
    const token = known.get(item.id)
    if (!token || item.kind !== 'permission' || item.token === token) return item
    changed = true
    return { ...item, token }
  })
  return changed ? out : items
}