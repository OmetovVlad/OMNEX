/** Настройки рабочего места, общие для всех устройств: порядок пунктов меню и кнопок, ширины панелей,
 *  тема, установленные темы и шаблоны, вид проводника и т. п. Источник правды — сервер
 *  (backend/app/ui_prefs.py); localStorage — их кеш, чтобы интерфейс стартовал сразу и работал без сети.
 *
 *  Не синхронизируются вещи, привязанные к устройству или вкладке: положения окон, черновики,
 *  последняя открытая папка, свёрнутые группы. */
import { api } from '../api'

const EXACT = new Set([
  'appearance:v1', 'layout:sizes:v1', 'theme', 'theme-mode', 'marketplace:v1',
  'fb:hidden', 'fb:layout', 'fb:favorites', 'services:scope',
  'ctxWarn', 'ctxAlert', 'ctxWarn:codex', 'ctxAlert:codex',
])
export const isSynced = (key: string) => EXACT.has(key)

/** Вкладка-источник: сервер рассылает изменения всем, своё эхо пропускаем. */
const ORIGIN = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`
const pending = new Map<string, string | null>()
/** Что эта вкладка уже показывает: соседняя вкладка того же браузера меняет общий localStorage раньше, чем приходит рассылка. */
const known = new Map<string, string | null>()
const listeners: { keys: string[]; callback: () => void }[] = []
let timer: number | undefined
let retry = 1000

function local(key: string) {
  try { return localStorage.getItem(key) } catch { return null }
}

function store(key: string, value: string | null) {
  try {
    if (value === null) localStorage.removeItem(key)
    else localStorage.setItem(key, value)
  } catch { /* без хранилища настройка живёт до перезагрузки и всё равно уходит на сервер */ }
}

export function readSynced(key: string) {
  const value = local(key)
  known.set(key, value)
  return value
}

/** Записать настройку: сразу в кеш, на сервер — пачкой через полсекунды. null — сбросить на всех устройствах. */
export function writeSynced(key: string, value: string | null) {
  known.set(key, value)
  if (local(key) === value && !pending.has(key)) return
  store(key, value)
  pending.set(key, value)
  schedule(400)
}

function schedule(delay: number) {
  window.clearTimeout(timer)
  timer = window.setTimeout(flush, delay)
}

function flush(keepalive = false) {
  if (!pending.size) return
  const values = Object.fromEntries(pending)
  pending.clear()
  api('/api/ui-prefs', { method: 'PATCH', json: { values, origin: ORIGIN }, keepalive }).then(() => { retry = 1000 }).catch(() => {
    // Сервер недоступен: вернуть в очередь (если поверх не записали новее) и повторить позже.
    for (const [key, value] of Object.entries(values)) if (!pending.has(key)) pending.set(key, value)
    retry = Math.min(retry * 2, 60_000)
    schedule(retry)
  })
}
window.addEventListener('pagehide', () => flush(true))

export function subscribeSynced(keys: string[], callback: () => void) {
  const entry = { keys, callback }
  listeners.push(entry)
  return () => { listeners.splice(listeners.indexOf(entry), 1) }
}

/** Настройки с сервера. full — полный список при подключении: настройки, которых на сервере ещё нет,
 *  этот браузер отправляет сам — так существующая настройка становится общей, а не теряется. */
export function applyServerPrefs(values: Record<string, unknown>, full: boolean, origin?: unknown) {
  if (origin === ORIGIN) return
  const changed = new Set<string>()
  for (const [key, value] of Object.entries(values)) {
    if (!isSynced(key) || (value !== null && typeof value !== 'string') || pending.has(key)) continue
    if (local(key) !== value) store(key, value)
    if (known.get(key) !== value) {
      known.set(key, value)
      changed.add(key)
    }
  }
  if (full) {
    try {
      for (let i = 0; i < localStorage.length; i++) {
        const key = localStorage.key(i)
        if (key && isSynced(key) && !(key in values) && !pending.has(key)) pending.set(key, localStorage.getItem(key))
      }
    } catch { /* нет хранилища — нечего отправлять */ }
    if (pending.size) schedule(0)
  }
  // Подписчики — в порядке подписки: установленные темы перечитываются раньше, чем применяется тема.
  for (const { keys, callback } of [...listeners]) {
    if (keys.some((key) => changed.has(key))) callback()
  }
}
