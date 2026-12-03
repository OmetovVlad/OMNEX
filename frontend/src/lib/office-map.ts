/**
 * Геометрия карты офиса (public/office/office.png, 924×156 пикселей).
 * Слева — задний двор с курилкой, через дверь — один длинный зал без стен:
 * восемь зон в ряд вдоль верхней стены, под ними свободный пол и ковровая дорожка.
 * Карта шире экрана и прокручивается по горизонтали.
 * Координаты — в пикселях карты; на экране они умножаются на масштаб.
 */
import type { OfficeZone } from '../types'

export const MAP = { w: 924, h: 156, src: '/office/office.png' }

/** Зоны карты: рабочие зоны от бэкенда плюс курилка, куда отдыхающие выходят сами. */
export type MapZone = OfficeZone | 'smoke'

type Room = { x0: number; x1: number; name: string; hint: string }

// Здание начинается за двором: его координаты сдвинуты на ширину двора.
const YARD = 172
const at = (x0: number, x1: number) => ({ x0: x0 + YARD, x1: x1 + YARD })

export const ROOMS: Record<MapZone, Room> = {
  smoke: { x0: 8, x1: 166, name: 'Курилка', hint: 'свободные агенты вышли перекурить' },
  lounge: { ...at(8, 95), name: 'Лаунж', hint: 'свободные агенты' },
  desk: { ...at(102, 189), name: 'Рабочие места', hint: 'думают, пишут, правят файлы' },
  library: { ...at(196, 283), name: 'Архив', hint: 'читают код и скиллы' },
  terminal: { ...at(290, 372), name: 'Серверная', hint: 'выполняют команды' },
  web: { ...at(376, 463), name: 'Интернет', hint: 'браузер и поиск' },
  workshop: { ...at(470, 557), name: 'Мастерская', hint: 'MCP и инструменты' },
  meeting: { ...at(564, 651), name: 'Переговорная', hint: 'планы и субагенты' },
  reception: { ...at(658, 744), name: 'Ресепшен', hint: 'ждут вашего ответа' },
}
export const ZONE_ORDER = Object.keys(ROOMS) as MapZone[]

// Свободный пол перед мебелью (она кончается на y≈97): два ряда мест, координата ступней.
const FLOOR_Y: [number, number] = [106, 116]
// Ковровая дорожка через весь зал (y 120–138), во дворе — мощёная дорожка на той же высоте;
// между ними дверь в левой стене здания (y 112–146).
export const LANE_Y = 129
const LABEL_Y = 3

// Курилка: места на мостовой перед скамейкой (x 55–87) и урной-пепельницей (x 93–100); вещи двора кончаются на y≈60.
const SMOKE_SPOTS = [
  { x: 92, y: 72 }, { x: 78, y: 74 }, { x: 104, y: 76 }, { x: 66, y: 72 }, { x: 86, y: 84 },
  { x: 116, y: 80 }, { x: 98, y: 87 }, { x: 72, y: 86 }, { x: 54, y: 78 }, { x: 110, y: 91 },
]

export function roomRect(zone: MapZone) {
  const { x0, x1 } = ROOMS[zone]
  return { x0, x1, cx: Math.round((x0 + x1) / 2) }
}

/** Подпись зоны — у верхней стены, над её мебелью. */
export function labelAnchor(zone: MapZone) {
  return { x: ROOMS[zone].x0 + 1, y: LABEL_Y }
}

const SLOT_COLUMNS = [2, 1, 3, 0, 4]
export const SLOTS_PER_ROOM = 10

/** Место в зоне: сначала центр ряда у мебели, потом края, потом ряд ближе к дорожке. */
export function slotPoint(zone: MapZone, slot: number) {
  const lap = Math.floor(slot / SLOTS_PER_ROOM)
  const index = slot % SLOTS_PER_ROOM
  if (zone === 'smoke') {
    const p = SMOKE_SPOTS[index]
    return { x: p.x - lap * 6, y: p.y + lap * 2 }
  }
  const { x0 } = ROOMS[zone]
  const [near, far] = FLOOR_Y
  const column = SLOT_COLUMNS[index % 5]
  const y = index < 5 ? near : far
  return { x: x0 + 12 + column * 15 + lap * 5 + (index < 5 ? 0 : 7), y: y + lap * 2 }
}

export type Point = { x: number; y: number }

const zoneAt = (x: number) => ZONE_ORDER.findIndex((z) => x <= ROOMS[z].x1 + 3)

/**
 * Путь по полу: внутри своей зоны — напрямую (между рядами пусто),
 * в другую зону — на дорожку, вдоль неё (во двор — через дверь) и к своему месту.
 * Мебель не пересекается: все точки маршрута лежат в полосе свободного пола.
 */
export function route(from: Point, to: Point): Point[] {
  if (zoneAt(from.x) === zoneAt(to.x)) return [from, to]
  const path: Point[] = [from, { x: from.x, y: LANE_Y }, { x: to.x, y: LANE_Y }, to]
  // убираем повторяющиеся точки, чтобы не было пауз
  return path.filter((p, i) => i === 0 || p.x !== path[i - 1].x || p.y !== path[i - 1].y)
}

export function pathLength(path: Point[]) {
  let total = 0
  for (let i = 1; i < path.length; i++) total += Math.hypot(path[i].x - path[i - 1].x, path[i].y - path[i - 1].y)
  return total
}
