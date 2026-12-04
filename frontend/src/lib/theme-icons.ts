import { create } from 'zustand'
import type { ThemeIcon } from './marketplace'

/** Иконка в формате lucide: <Icon icon={...} /> рисует её с теми же размером, толщиной линий и подписями. */
export type IconData = { name: string; width: number; height: number; node: [string, Record<string, string>][] }

/** Иконки активной темы по id lucide (send, arrow-down-to-line…). Пусто — стандартные иконки. */
export const useThemeIcons = create<{ icons: Record<string, IconData> }>(() => ({ icons: {} }))

// Сервер уже очистил спрайт (theme_assets.py); здесь — та же проверка ещё раз, на случай подменённого localStorage.
const SHAPES = new Set(['path', 'circle', 'ellipse', 'line', 'polyline', 'polygon', 'rect'])
const ATTRS: Record<string, string> = {
  d: 'd', cx: 'cx', cy: 'cy', r: 'r', rx: 'rx', ry: 'ry', x: 'x', y: 'y', x1: 'x1', y1: 'y1', x2: 'x2', y2: 'y2',
  width: 'width', height: 'height', points: 'points', transform: 'transform', fill: 'fill', stroke: 'stroke',
  'stroke-width': 'strokeWidth', 'stroke-linecap': 'strokeLinecap', 'stroke-linejoin': 'strokeLinejoin',
  'stroke-miterlimit': 'strokeMiterlimit', 'stroke-dasharray': 'strokeDasharray', 'stroke-dashoffset': 'strokeDashoffset',
  'fill-rule': 'fillRule', 'clip-rule': 'clipRule', opacity: 'opacity', 'fill-opacity': 'fillOpacity', 'stroke-opacity': 'strokeOpacity',
}
const SAFE_VALUE = /^[A-Za-z0-9#.,+\-\s()]{0,20000}$/

export function toIconData(id: string, icon: ThemeIcon): IconData | null {
  if (!/^[a-z0-9][a-z0-9-]{0,63}$/.test(id) || !Array.isArray(icon?.node) || !(icon.width > 0) || !(icon.height > 0)) return null
  const node: IconData['node'] = []
  for (const entry of icon.node) {
    const [tag, attrs] = Array.isArray(entry) ? entry : []
    if (typeof tag !== 'string' || !SHAPES.has(tag) || !attrs || typeof attrs !== 'object') return null
    const clean: Record<string, string> = {}
    for (const [key, value] of Object.entries(attrs)) {
      if (!(key in ATTRS) || typeof value !== 'string' || !SAFE_VALUE.test(value) || /url\s*\(/i.test(value)) return null
      clean[ATTRS[key]] = value
    }
    node.push([tag, clean])
  }
  return node.length ? { name: id, width: icon.width, height: icon.height, node } : null
}

export function setThemeIcons(icons: Record<string, ThemeIcon> | undefined) {
  const next: Record<string, IconData> = {}
  for (const [id, icon] of Object.entries(icons ?? {})) {
    const data = toIconData(id, icon)
    if (data) next[id] = data
  }
  useThemeIcons.setState({ icons: next })
}
