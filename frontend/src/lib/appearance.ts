import { readSynced, subscribeSynced, writeSynced } from './synced'
import { AlarmClock, Bot, Building2, Sparkles, Store, Workflow } from './icons'
import { create } from 'zustand'

/**
 * Настройки оформления, общие для всех устройств (хранятся на сервере, lib/synced.ts): ширина контента,
 * ручка ширины в чате, порядок и видимость кнопок бокового меню и панели инструментов.
 */
/** Пункты бокового меню над списком проектов; порядок и видимость настраиваются в «Оформлении». */
export const NAV_ITEMS = [
  { id: 'jobs', label: 'Задания', icon: AlarmClock },
  { id: 'scenarios', label: 'Сценарии', icon: Workflow },
  { id: 'office', label: 'Офис агентов', icon: Building2 },
  { id: 'skills', label: 'Скиллы', icon: Sparkles },
  { id: 'agents', label: 'Агенты', icon: Bot },
  { id: 'marketplace', label: 'Маркетплейс', icon: Store },
] as const

export type WidthMode = 'fixed' | 'percent' | 'full'
export type ListPrefs = { order: string[]; hidden: string[] }
export type ListKey = 'nav' | 'tools'
type Appearance = {
  width: WidthMode
  percent: number
  resizer: boolean
  recentChats: number
  nav: ListPrefs
  tools: ListPrefs
}

export const PERCENT = { min: 40, max: 100, default: 80 } as const
export const DEFAULT_RECENT_CHATS = 5
const STORAGE_KEY = 'appearance:v1' // общая для всех устройств (lib/synced.ts)
const EMPTY: ListPrefs = { order: [], hidden: [] }
const DEFAULTS: Appearance = { width: 'fixed', percent: PERCENT.default, resizer: true, recentChats: DEFAULT_RECENT_CHATS, nav: EMPTY, tools: EMPTY }

const strings = (value: unknown) => Array.isArray(value) ? value.filter((x): x is string => typeof x === 'string') : []
const list = (value: any): ListPrefs => ({ order: strings(value?.order), hidden: strings(value?.hidden) })
const clampPercent = (value: number) => Math.round(Math.max(PERCENT.min, Math.min(PERCENT.max, Number.isFinite(value) ? value : PERCENT.default)))
const validChatCount = (value: unknown): value is number => typeof value === 'number' && Number.isSafeInteger(value) && value >= 1

function saved(): Appearance {
  try {
    const raw = JSON.parse(readSynced(STORAGE_KEY) || 'null')
    if (!raw || typeof raw !== 'object') return DEFAULTS
    return {
      width: raw.width === 'percent' || raw.width === 'full' ? raw.width : 'fixed',
      percent: clampPercent(raw.percent),
      resizer: raw.resizer !== false,
      recentChats: validChatCount(raw.recentChats) ? raw.recentChats : DEFAULT_RECENT_CHATS,
      nav: list(raw.nav),
      tools: list(raw.tools),
    }
  } catch { return DEFAULTS }
}

export const useAppearance = create<Appearance>(() => saved())
useAppearance.subscribe((state) => writeSynced(STORAGE_KEY, JSON.stringify(state)))
subscribeSynced([STORAGE_KEY], () => useAppearance.setState(saved()))

export const setWidthMode = (width: WidthMode) => useAppearance.setState({ width })
export const setWidthPercent = (percent: number) => useAppearance.setState({ percent: clampPercent(percent) })
export const setResizer = (resizer: boolean) => useAppearance.setState({ resizer })
export function setRecentChats(value: number) {
  if (validChatCount(value)) useAppearance.setState({ recentChats: value })
  return useAppearance.getState().recentChats
}

/** Значение для --content-width: пиксели, проценты области или вся ширина. */
export function contentWidthCss(mode: WidthMode, px: number, percent: number) {
  return mode === 'full' ? '100%' : mode === 'percent' ? `${percent}%` : `${px}px`
}

/**
 * Все элементы в порядке пользователя. Новые (которых ещё нет в сохранённом порядке)
 * встают сразу за своим соседом из порядка по умолчанию, а не в конец списка.
 */
export function arrange<T extends { id: string }>(items: readonly T[], prefs: ListPrefs): T[] {
  const byId = new Map(items.map((item) => [item.id, item]))
  const result = prefs.order.filter((id) => byId.has(id))
  items.forEach((item, index) => {
    if (result.includes(item.id)) return
    const before = items.slice(0, index).reverse().find((x) => result.includes(x.id))
    result.splice(before ? result.indexOf(before.id) + 1 : 0, 0, item.id)
  })
  return result.map((id) => byId.get(id)!)
}

/** Видимые элементы в порядке пользователя. */
export function visibleItems<T extends { id: string }>(items: readonly T[], prefs: ListPrefs): T[] {
  const hidden = new Set(prefs.hidden)
  return arrange(items, prefs).filter((item) => !hidden.has(item.id))
}

export function toggleHidden(key: ListKey, id: string) {
  useAppearance.setState((s) => {
    const hidden = s[key].hidden.includes(id) ? s[key].hidden.filter((x) => x !== id) : [...s[key].hidden, id]
    return { [key]: { ...s[key], hidden } }
  })
}

/** Сдвинуть элемент на step позиций в полном (с учётом скрытых) порядке. */
export function moveItem(key: ListKey, ids: string[], id: string, step: number) {
  const from = ids.indexOf(id)
  const to = from + step
  if (from < 0 || to < 0 || to >= ids.length) return
  const order = [...ids]
  order.splice(from, 1)
  order.splice(to, 0, id)
  useAppearance.setState((s) => ({ [key]: { ...s[key], order } }))
}

export function resetList(key: ListKey) {
  useAppearance.setState({ [key]: EMPTY })
}
