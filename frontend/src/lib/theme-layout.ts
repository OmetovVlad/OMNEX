import { useSyncExternalStore } from 'react'
import { create } from 'zustand'

/**
 * Раскладка из темы v2: CSS-сетка из четырёх областей. Тема задаёт только расстановку,
 * размеры дорожек считает Omnex: колонки и строки с main растягиваются, остальные — по содержимому.
 * Правила проверки совпадают с layout_places() в backend/app/marketplace.py.
 */
export const LAYOUT_SLOTS = ['sidebar', 'main', 'panel', 'rail'] as const
export type LayoutSlot = typeof LAYOUT_SLOTS[number]
export type Place = 'left' | 'right' | 'top' | 'bottom'
export type ShellLayout = { areas: string; columns: string; rows: string; places: Record<Exclude<LayoutSlot, 'main'>, Place> }

const ROW = /^(?:sidebar|main|panel|rail|\.)(?: (?:sidebar|main|panel|rail|\.)){0,5}$/

export function parseLayout(areas: unknown): ShellLayout | null {
  if (!Array.isArray(areas) || areas.length < 1 || areas.length > 4 || !areas.every((row) => typeof row === 'string' && ROW.test(row))) return null
  const grid = (areas as string[]).map((row) => row.split(' '))
  if (new Set(grid.map((row) => row.length)).size !== 1) return null
  const boxes = new Map<string, { x0: number; y0: number; x1: number; y1: number; count: number }>()
  grid.forEach((row, y) => row.forEach((name, x) => {
    if (name === '.') return
    const box = boxes.get(name) ?? { x0: x, y0: y, x1: x, y1: y, count: 0 }
    boxes.set(name, { x0: Math.min(box.x0, x), y0: Math.min(box.y0, y), x1: Math.max(box.x1, x), y1: Math.max(box.y1, y), count: box.count + 1 })
  }))
  if (boxes.size !== LAYOUT_SLOTS.length || !LAYOUT_SLOTS.every((slot) => boxes.has(slot))) return null
  for (const box of boxes.values()) if (box.count !== (box.x1 - box.x0 + 1) * (box.y1 - box.y0 + 1)) return null
  const main = boxes.get('main')!
  const places = {} as ShellLayout['places']
  for (const slot of ['sidebar', 'panel', 'rail'] as const) {
    const box = boxes.get(slot)!
    const sides = ([['left', box.x1 < main.x0], ['right', box.x0 > main.x1], ['top', box.y1 < main.y0], ['bottom', box.y0 > main.y1]] as const)
      .filter(([, ok]) => ok)
    if (sides.length !== 1) return null
    places[slot] = sides[0][0]
  }
  const track = (inMain: boolean) => inMain ? 'minmax(0, 1fr)' : 'auto'
  return {
    areas: grid.map((row) => `"${row.join(' ')}"`).join(' '),
    columns: grid[0].map((_, x) => track(x >= main.x0 && x <= main.x1)).join(' '),
    rows: grid.map((_, y) => track(y >= main.y0 && y <= main.y1)).join(' '),
    places,
  }
}

/** Раскладка активной темы; null — стандартная. Ставит applyTheme(). */
export const useThemeLayout = create<{ layout: ShellLayout | null }>(() => ({ layout: null }))

/** Своя раскладка включается только от 1024px: ниже боковое меню и панели живут в шторках. */
const desktop = window.matchMedia('(min-width: 1024px)')
const subscribeDesktop = (listener: () => void) => {
  desktop.addEventListener('change', listener)
  return () => desktop.removeEventListener('change', listener)
}

/** Раскладка, которая действует прямо сейчас: с учётом ширины окна. */
export function useShellLayout(): ShellLayout | null {
  const layout = useThemeLayout((s) => s.layout)
  const wide = useSyncExternalStore(subscribeDesktop, () => desktop.matches)
  return wide ? layout : null
}

/** С какой стороны элемента ручка размера и меняет ли она высоту вместо ширины. */
export function resizeEdge(place: Place | undefined, fallback: 'left' | 'right') {
  if (place === 'top') return 'bottom' as const
  if (place === 'bottom') return 'top' as const
  if (place === 'left') return 'right' as const
  if (place === 'right') return 'left' as const
  return fallback
}
