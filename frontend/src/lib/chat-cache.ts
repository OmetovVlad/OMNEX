/** Офлайн-кеш списков, историй и картинок чатов вошедшего пользователя сервера в IndexedDB.
 *  Ключи записей разделены префиксом scope; настройки живут отдельно в localStorage. Сбой
 *  IndexedDB трактуется как отсутствие кеша: наружу функции никогда не бросают. */
import type { Item, SessionInfo } from '../types'

export type CachedList = { version: string; sessions: SessionInfo[] }
export type CachedHistory = { version: string; previous: string; items: Item[] }
export type CacheSettings = { enabled: boolean; images: boolean; limitMB: number }
export type CacheStats = { bytes: number; mediaBytes: number; chats: number; lastSync: number; available: boolean }

const SETTINGS_KEY = 'chatCache:settings:v1'
const SCOPE_KEY = 'chatCache:scope:v1'
const DB_NAME = 'omnex-chat-cache'
const DEFAULTS: CacheSettings = { enabled: true, images: true, limitMB: 100 }
/** Мета-описания тел записей; вытеснение по дате обращения работает только по ним. */
type MetaRec = { kind: 'list' | 'history' | 'media'; sid: string; bytes: number; at: number }

/** Привязка последнего успешного входа: нужна, чтобы открыть сохранённый чат до ответа сети. */
export function savedCacheScope(): string | null {
  try { return localStorage.getItem(SCOPE_KEY) || null } catch { return null }
}

let scope: string | null = savedCacheScope()
/** Растёт при смене scope и очистке: асинхронные операции прошлой эпохи сами отсеиваются. */
let epoch = 0
let dbPromise: Promise<IDBDatabase | null> | undefined

// Идентификаторы экранируем, чтобы они не слились с разделителем.
const enc = (s: string) => encodeURIComponent(s)
const listKey = (sc: string) => `${enc(sc)}|list`
const histKey = (sc: string, sid: string) => `${enc(sc)}|h|${enc(sid)}`
const mediaPrefix = (sc: string, sid?: string) => `${enc(sc)}|m|${sid ? `${enc(sid)}|` : ''}`
const syncKey = (sc: string) => `${enc(sc)}|sync`
const rangeOf = (prefix: string) => IDBKeyRange.bound(prefix, `${prefix}\uffff`)

function normalizeSettings(raw: unknown): CacheSettings {
  const v = (raw !== null && typeof raw === 'object' ? raw : {}) as Record<string, unknown>
  const limit = Number(v.limitMB)
  return {
    enabled: typeof v.enabled === 'boolean' ? v.enabled : DEFAULTS.enabled,
    images: typeof v.images === 'boolean' ? v.images : DEFAULTS.images,
    limitMB: Number.isFinite(limit) && limit > 0 ? limit : DEFAULTS.limitMB,
  }
}

export function cacheSettings(): CacheSettings {
  try { return normalizeSettings(JSON.parse(localStorage.getItem(SETTINGS_KEY) ?? 'null')) }
  catch { return { ...DEFAULTS } }
}

/** Кеш активен только для авторизованного scope при включённом кеше. */
export function cacheActive(): boolean {
  return scope !== null && cacheSettings().enabled
}

/** Вызывает store при входе/выходе: смена scope объявляет отложенные записи старого недействительными.
 *  Scope хранится в localStorage: при следующем открытии офлайн кэш уже привязан к пользователю. */
export function setCacheScope(next: string | null) {
  const value = next || null
  try {
    if (value) localStorage.setItem(SCOPE_KEY, value)
    else localStorage.removeItem(SCOPE_KEY)
  } catch { /* без localStorage останется кэш до перезагрузки */ }
  if (value === scope) return
  scope = value
  epoch++
}

function openDb(): Promise<IDBDatabase | null> {
  if (!dbPromise) {
    dbPromise = new Promise((resolve) => {
      const fail = () => { dbPromise = undefined; resolve(null) } // следующая операция попробует снова
      try {
        const req = indexedDB.open(DB_NAME, 1)
        req.onupgradeneeded = () => {
          const db = req.result
          if (!db.objectStoreNames.contains('meta')) db.createObjectStore('meta')
          if (!db.objectStoreNames.contains('data')) db.createObjectStore('data')
        }
        req.onsuccess = () => {
          const db = req.result
          // Закрытие соединения (смена версии другой вкладкой, выгрузка страницы) сбрасывает
          // промис, иначе все транзакции навсегда остались бы на мёртвой базе.
          db.onversionchange = () => db.close()
          db.addEventListener('close', () => { dbPromise = undefined })
          resolve(db)
        }
        req.onerror = fail
        req.onblocked = fail
      } catch { fail() }
    })
  }
  return dbPromise
}

function result<T>(req: IDBRequest<T>): Promise<T | undefined> {
  return new Promise((resolve) => {
    req.onsuccess = () => resolve(req.result)
    req.onerror = () => resolve(undefined)
  })
}

/** Транзакция, которая никогда не отклоняется: любая неудача — это false. */
function run(db: IDBDatabase, mode: IDBTransactionMode, stores: string[], work: (tx: IDBTransaction) => void): Promise<boolean> {
  return new Promise((resolve) => {
    let tx: IDBTransaction
    try { tx = db.transaction(stores, mode) } catch { resolve(false); return }
    tx.oncomplete = () => resolve(true)
    tx.onabort = () => resolve(false)
    tx.onerror = () => resolve(false)
    try { work(tx) } catch { resolve(false) }
  })
}

function readMetas(db: IDBDatabase): Promise<[string, unknown][]> {
  return new Promise((resolve) => {
    const rows: [string, unknown][] = []
    let tx: IDBTransaction
    try { tx = db.transaction(['meta'], 'readonly') } catch { resolve(rows); return }
    const req = tx.objectStore('meta').openCursor()
    req.onsuccess = () => {
      const cursor = req.result
      if (!cursor) { resolve(rows); return }
      rows.push([String(cursor.primaryKey), cursor.value])
      cursor.continue()
    }
    req.onerror = () => resolve(rows)
  })
}

function isMetaRec(v: unknown): v is MetaRec {
  if (v === null || typeof v !== 'object') return false
  const r = v as Record<string, unknown>
  return (r.kind === 'list' || r.kind === 'history' || r.kind === 'media')
    && typeof r.sid === 'string' && typeof r.bytes === 'number' && typeof r.at === 'number'
}

function dropKeys(db: IDBDatabase, keys: string[]): Promise<boolean> {
  return run(db, 'readwrite', ['meta', 'data'], (tx) => {
    for (const key of keys) { tx.objectStore('meta').delete(key); tx.objectStore('data').delete(key) }
  })
}

function dropRange(db: IDBDatabase, range: IDBKeyRange): Promise<boolean> {
  return run(db, 'readwrite', ['meta', 'data'], (tx) => {
    tx.objectStore('meta').delete(range)
    tx.objectStore('data').delete(range)
  })
}

/** Дата последнего обращения живёт только в meta — тело при чтении не перезаписывается. */
function touchMeta(db: IDBDatabase, key: string) {
  void run(db, 'readwrite', ['meta'], (tx) => {
    const store = tx.objectStore('meta')
    const req = store.get(key)
    req.onsuccess = () => {
      const rec = req.result
      if (isMetaRec(rec)) store.put({ ...rec, at: Date.now() }, key)
    }
  })
}

function byteSize(value: unknown): number {
  try { return new Blob([JSON.stringify(value) ?? '']).size } catch { return 0 }
}

/** Токен разрешения обнуляем. неотправленное сообщение (pending) или data:-URL во вложениях
 *  означают, что снимок ещё не доехал до сервера: такой снимок пропускаем целиком, а не
 *  переписываем данные. */
function preparedItems(items: Item[]): Item[] | null {
  if (items.some((it) => it.kind === 'user' && (it.pending === true || it.media?.some((m) => m.startsWith('data:'))))) return null
  let out: Item[] | null = null
  for (let i = 0; i < items.length; i++) {
    const it = items[i]
    if (it.kind === 'permission' && it.token) { out ??= items.slice(); out[i] = { ...it, token: '' } }
  }
  return out ?? items
}

// Валидация прочитанного: битая запись отклоняется целиком, без выборочного фильтрования.
function validateList(rec: unknown): CachedList | null {
  if (rec === null || typeof rec !== 'object') return null
  const v = rec as Partial<CachedList>
  if (typeof v.version !== 'string' || !Array.isArray(v.sessions)) return null
  for (const s of v.sessions) {
    if (s === null || typeof s !== 'object' || typeof s.id !== 'string' || typeof s.title !== 'string') return null
  }
  return v as CachedList
}

function validateHistory(rec: unknown): CachedHistory | null {
  if (rec === null || typeof rec !== 'object') return null
  const v = rec as Partial<CachedHistory>
  if (typeof v.version !== 'string' || typeof v.previous !== 'string' || !Array.isArray(v.items)) return null
  for (const it of v.items) {
    if (it === null || typeof it !== 'object' || typeof it.id !== 'string' || typeof it.kind !== 'string') return null
  }
  return v as CachedHistory
}

async function put(key: string, kind: MetaRec['kind'], sid: string, data: unknown): Promise<void> {
  if (!cacheActive()) return
  const ep = epoch
  const db = await openDb()
  if (!db || !scope || ep !== epoch) return // scope сменился, пока ждали базу: запись отменяется
  const sc = scope
  const ok = await run(db, 'readwrite', ['meta', 'data'], (tx) => {
    tx.objectStore('meta').put({ kind, sid, bytes: byteSize(data), at: Date.now() }, key)
    tx.objectStore('data').put(data, key)
    tx.objectStore('meta').put({ at: Date.now() }, syncKey(sc))
  })
  if (ok) await enforceLimit(db)
}

/** Вытесняем давно не открытые картинки, затем истории, пока сумма байтов не влезет в лимит.
 *  Список сохраняем всегда. Тела не читаются: размеры и даты берутся из meta. */
async function enforceLimit(db: IDBDatabase): Promise<void> {
  if (!scope) return
  const prefix = `${enc(scope)}|`
  const limit = Math.round(cacheSettings().limitMB * 1_048_576)
  const rows: [string, MetaRec][] = []
  for (const row of await readMetas(db)) if (row[0].startsWith(prefix) && isMetaRec(row[1])) rows.push([row[0], row[1]])
  let total = rows.reduce((sum, [, rec]) => sum + rec.bytes, 0)
  if (total <= limit) return
  rows.sort(([, a], [, b]) => a.at - b.at)
  const doomed = new Set<string>()
  const take = (row: [string, MetaRec]) => { if (!doomed.has(row[0])) { doomed.add(row[0]); total -= row[1].bytes } }
  for (const row of rows) { if (total <= limit) break; if (row[1].kind === 'media') take(row) }
  const lostChats = new Set<string>()
  for (const row of rows) {
    if (total <= limit) break
    if (row[1].kind === 'history') { take(row); lostChats.add(row[1].sid) }
  }
  for (const row of rows) if (row[1].kind === 'media' && lostChats.has(row[1].sid)) take(row)
  if (doomed.size) await dropKeys(db, [...doomed])
}

// ---- Публичный API.
export async function readList(): Promise<CachedList | null> {
  try {
    const sc = scope
    if (!sc || !cacheSettings().enabled) return null
    const ep = epoch
    const db = await openDb()
    const key = listKey(sc)
    const rec = db ? await result(db.transaction(['data'], 'readonly').objectStore('data').get(key)) : undefined
    if (!db || ep !== epoch) return null // scope сменился во время чтения: результат старой эпохи
    if (rec === undefined) return null
    const value = validateList(rec)
    if (!value) { await dropKeys(db, [key]); return null }
    touchMeta(db, key)
    return value
  } catch { return null }
}

export async function writeList(value: CachedList): Promise<void> {
  try {
    const sc = scope
    if (!sc || !cacheSettings().enabled || !validateList(value)) return
    await put(listKey(sc), 'list', '', value)
  } catch { /* кеш — не источник правды */ }
}

export async function readHistory(sid: string): Promise<CachedHistory | null> {
  try {
    const sc = scope
    if (!sc || !cacheSettings().enabled || !sid) return null
    const ep = epoch
    const db = await openDb()
    const key = histKey(sc, sid)
    const rec = db ? await result(db.transaction(['data'], 'readonly').objectStore('data').get(key)) : undefined
    if (!db || ep !== epoch) return null
    if (rec === undefined) return null
    const value = validateHistory(rec)
    if (!value) { await dropKeys(db, [key]); return null }
    touchMeta(db, key)
    return value
  } catch { return null }
}

export async function writeHistory(sid: string, value: CachedHistory): Promise<void> {
  try {
    const sc = scope
    if (!sc || !cacheSettings().enabled || !sid) return
    const items = preparedItems(value.items)
    if (!items) return
    const snapshot = items === value.items ? value : { ...value, items }
    if (!validateHistory(snapshot)) return
    await put(histKey(sc, sid), 'history', sid, snapshot)
  } catch { /* без кеша интерфейс просто спросит сервер */ }
}

/** Забытая история уносит свои картинки одной транзакцией: точный ключ и диапазон media по sid. */
export async function forgetHistory(sid: string): Promise<void> {
  try {
    const sc = scope
    if (!sc || !sid) return
    const db = await openDb()
    if (!db) return
    const history = histKey(sc, sid)
    const media = rangeOf(mediaPrefix(sc, sid))
    await run(db, 'readwrite', ['meta', 'data'], (tx) => {
      tx.objectStore('meta').delete(history)
      tx.objectStore('data').delete(history)
      tx.objectStore('meta').delete(media)
      tx.objectStore('data').delete(media)
    })
  } catch { /* без кеша достаточно повторить запрос у сервера */ }
}

export async function readMedia(sid: string, key: string): Promise<string | null> {
  try {
    const sc = scope
    if (!sc || !cacheSettings().enabled || !cacheSettings().images || !sid || !key) return null
    const ep = epoch
    const db = await openDb()
    const record = `${mediaPrefix(sc, sid)}${enc(key)}`
    const rec = db ? await result(db.transaction(['data'], 'readonly').objectStore('data').get(record)) : undefined
    if (!db || ep !== epoch) return null
    if (typeof rec !== 'string' || !rec) return null
    touchMeta(db, record)
    return rec
  } catch { return null }
}

export async function writeMedia(sid: string, key: string, src: string): Promise<void> {
  try {
    const sc = scope
    if (!sc || !cacheSettings().enabled || !cacheSettings().images || !sid || !key || typeof src !== 'string' || !src) return
    await put(`${mediaPrefix(sc, sid)}${enc(key)}`, 'media', sid, src)
  } catch { /* картинка не закэшируется — запросим заново при показе */ }
}

/** Очищает кеш активного scope (настройки не трогает). Удаляет по сохранённому scope даже если
 *  вызывающий сбросил его во время ожидания: одна транзакция по ключевому диапазону. */
export async function clearCache(): Promise<void> {
  epoch++ // отложенные записи этого scope отменяются, даже если уже в полёте
  try {
    const sc = scope
    if (!sc) return
    const db = await openDb()
    if (!db) return
    await dropRange(db, rangeOf(`${enc(sc)}|`))
  } catch { /* недоступную базу очистить нечем и нечего бояться */ }
}

export async function cacheStats(): Promise<CacheStats> {
  const stats: CacheStats = { bytes: 0, mediaBytes: 0, chats: 0, lastSync: 0, available: false }
  try {
    const db = await openDb()
    if (!db) return stats
    stats.available = true
    const sc = scope
    if (!sc) return stats
    const prefix = `${enc(sc)}|`
    for (const [key, value] of await readMetas(db)) {
      if (!key.startsWith(prefix) || !isMetaRec(value)) continue
      stats.bytes += value.bytes
      if (value.kind === 'media') stats.mediaBytes += value.bytes
      if (value.kind === 'history') stats.chats++
    }
    const stamp = await result(db.transaction(['meta'], 'readonly').objectStore('meta').get(syncKey(sc)))
    if (stamp !== null && typeof stamp === 'object' && typeof (stamp as Record<string, unknown>).at === 'number') {
      stats.lastSync = (stamp as { at: number }).at
    }
    return stats
  } catch { return stats }
}

export async function updateCacheSettings(patch: Partial<CacheSettings>): Promise<void> {
  const next = normalizeSettings({ ...cacheSettings(), ...patch })
  try { localStorage.setItem(SETTINGS_KEY, JSON.stringify(next)) }
  catch { /* без хранилища настройка живёт до перезагрузки страницы */ }
  try {
    if (!next.enabled) { await clearCache(); return } // выключение стирает кеш, настройки остаются
    const sc = scope
    if (!sc) return
    const db = await openDb()
    if (!db) return
    if (!next.images) await dropRange(db, rangeOf(mediaPrefix(sc))) // выключение картинок — только картинки
    await enforceLimit(db) // независимо от images: ужесточение limitMB прижимает истории
  } catch { /* настройки уже сохранены; кеш подчистится в следующий раз */ }
}