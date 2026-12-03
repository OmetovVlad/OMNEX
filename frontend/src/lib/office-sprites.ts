/**
 * Пиксельные спрайты «Офиса агентов».
 * Шаблоны описывают левую половину фигуры (последний столбец — ось симметрии),
 * контур в 1 пиксель добавляется автоматически. Листы кадров рисуются в canvas
 * один раз на палитру и кешируются как data URL.
 */
import type { AgentEngine } from '../types'

type Grid = string[][]
export type SpriteState = 'idle' | 'walk' | 'work' | 'wave' | 'sleep' | 'smoke'
export type Sheet = { url: string; frames: number; w: number; h: number; ms: number }

const OUTLINE = '#1a1424'
// Мелкие детали без контура: сигарета и огонёк.
const BARE = new Set(['w', 'r', 'R'])

// Человечек: 11×17 без контура. h — волосы, s/S — кожа, e — глаза, c/C — рубашка, a — бейдж аккаунта, p — брюки, b — обувь.
const PERSON = [
  '...hhh',
  '..hhhh',
  '.hhhhh',
  '.hhsss',
  '.hsess',
  '.sssss',
  '..ssss',
  '....ss',
  '..cccc',
  '.ccccc',
  'cCcccc',
  'cCcccc',
  'sCcccc',
  '..pppp',
  '..ppp.',
  '..ppp.',
  '..bbb.',
]

// Субагент — маленький робот: m/M — корпус, g — светящиеся глаза, a — антенна, c — цвет движка родителя.
const ROBOT = [
  '....a',
  '....m',
  '.mmmm',
  '.mgmm',
  '.mmmm',
  '..MMM',
  '.cccc',
  'mcccc',
  '.cccc',
  '.mm..',
]

function mirror(half: string[]): Grid {
  return half.map((row) => {
    const left = row.split('')
    return [...left, ...left.slice(0, -1).reverse()]
  })
}

const clone = (g: Grid): Grid => g.map((r) => [...r])

function put(g: Grid, y: number, x: number, ch: string) {
  if (g[y] && x >= 0 && x < g[y].length) g[y][x] = ch
}

/** Кадры состояния: правки поверх базовой фигуры. */
function personFrames(state: SpriteState): Grid[] {
  const base = mirror(PERSON)
  put(base, 9, 3, 'a') // бейдж на груди
  const W = base[0].length
  if (state === 'walk') {
    const a = clone(base), b = clone(base)
    // шаг: одна нога поднята, руки в противофазе
    for (const [g, leg, arm] of [[a, [2, 3, 4], 0], [b, [6, 7, 8], W - 1]] as const) {
      for (const x of leg) { put(g, 16, x, '.'); put(g, 15, x, 'b') }
      put(g, 12, arm, 'c'); put(g, 11, arm, 's')
    }
    return [a, base, b, base]
  }
  if (state === 'work') {
    // руки перед собой: печатает
    const a = clone(base), b = clone(base)
    for (const g of [a, b]) {
      put(g, 12, 0, '.'); put(g, 12, W - 1, '.')
      put(g, 11, 0, '.'); put(g, 11, W - 1, '.')
    }
    put(a, 11, 2, 's'); put(a, 12, W - 3, 's')
    put(b, 12, 2, 's'); put(b, 11, W - 3, 's')
    return [a, b]
  }
  if (state === 'wave') {
    // рука поднята над головой: ждёт вас
    const a = clone(base), b = clone(base)
    for (const g of [a, b]) {
      for (const y of [10, 11, 12]) put(g, y, W - 1, '.')
      put(g, 9, W - 1, 'c'); put(g, 8, W - 1, 'c')
    }
    put(a, 7, W - 1, 's'); put(a, 6, W - 1, 's')
    put(b, 6, W - 1, 's'); put(b, 5, W - 1, 's')
    return [a, b]
  }
  if (state === 'smoke') {
    // курит: рука с сигаретой опущена — подносит ко рту, огонёк разгорается — опускает
    const down = clone(base), up = clone(base), puff = clone(base)
    put(down, 13, W - 1, 'w'); put(down, 14, W - 1, 'R') // сигарета в опущенной руке, огонёк вниз
    for (const g of [up, puff]) {
      for (const y of [11, 12]) put(g, y, W - 1, '.')
      put(g, 10, W - 1, 'c'); put(g, 9, W - 1, 'c'); put(g, 8, W - 1, 'c') // рука согнута к лицу
      put(g, 7, W - 2, 's'); put(g, 7, W - 1, 's') // кисть у рта
      put(g, 6, W - 2, 'w') // сигарета во рту
    }
    put(up, 6, W - 1, 'r'); put(puff, 6, W - 1, 'R') // затяжка: огонёк вспыхивает
    put(puff, 4, 3, 'S'); put(puff, 4, W - 4, 'S') // прикрыл глаза
    return [down, down, down, up, puff, puff, up, down]
  }
  if (state === 'sleep') {
    const a = clone(base)
    put(a, 4, 3, 'S'); put(a, 4, W - 4, 'S') // закрытые глаза
    return [a]
  }
  const blink = clone(base)
  put(blink, 4, 3, 's'); put(blink, 4, W - 4, 's')
  return [base, base, base, blink]
}

function robotFrames(state: SpriteState): Grid[] {
  const base = mirror(ROBOT)
  const lit = clone(base)
  put(lit, 0, 4, 'g')
  if (state === 'walk') {
    const a = clone(base), b = clone(base)
    put(a, 9, 1, '.'); put(a, 8, 1, 'm')
    put(b, 9, 7, '.'); put(b, 8, 7, 'm')
    return [a, b]
  }
  return state === 'work' ? [base, lit] : [base, base, lit]
}

function outlined(g: Grid): Grid {
  const h = g.length + 2, w = g[0].length + 2
  const out: Grid = Array.from({ length: h }, (_, y) => Array.from({ length: w }, (_, x) => g[y - 1]?.[x - 1] ?? '.'))
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      if (out[y][x] !== '.') continue
      const near = [[0, 1], [1, 0], [0, -1], [-1, 0]].some(([dy, dx]) => {
        const v = g[y - 1 + dy]?.[x - 1 + dx]
        return v !== undefined && v !== '.' && v !== 'o' && !BARE.has(v)
      })
      if (near) out[y][x] = 'o'
    }
  }
  return out
}

// --- палитры ---
export const ENGINE_COLOR: Record<AgentEngine, [string, string]> = {
  claude: ['#d97757', '#a9533a'],
  codex: ['#2aa889', '#1b7862'],
  api: ['#8f6ff0', '#6447c4'],
}
const HAIR = ['#2b1d16', '#5a3a22', '#8a5a2b', '#c9a15a', '#24242c', '#9c3b2a', '#70737f', '#e3cf9d']
const SKIN = ['#f2c9a0', '#e0a982', '#c68863', '#9a6446', '#f6d6b6']

export function hash(text: string): number {
  let h = 2166136261
  for (let i = 0; i < text.length; i++) h = Math.imul(h ^ text.charCodeAt(i), 16777619)
  return h >>> 0
}

/** Цвет аккаунта: одинаковый для всех его агентов, бейдж на груди и метки в списке. */
export function accountColor(account: string | null): string {
  if (!account) return '#e8e2d0'
  return `hsl(${hash(account) % 360} 75% 62%)`
}

function shade(hex: string, k: number): string {
  const n = parseInt(hex.slice(1), 16)
  const c = [(n >> 16) & 255, (n >> 8) & 255, n & 255].map((v) => Math.max(0, Math.min(255, Math.round(v * k))))
  return `rgb(${c.join(',')})`
}

export type Look = { kind: 'person' | 'robot'; engine: AgentEngine; seed: string; account: string | null }

function palette(look: Look): Record<string, string> {
  const [shirt, shirtShadow] = ENGINE_COLOR[look.engine] ?? ENGINE_COLOR.claude
  const h = hash(look.seed)
  const hair = HAIR[h % HAIR.length]
  const skin = SKIN[(h >>> 8) % SKIN.length]
  return {
    o: OUTLINE, e: OUTLINE, h: hair, H: shade(hair, .75), s: skin, S: shade(skin, .82),
    c: shirt, C: shirtShadow, a: accountColor(look.account), p: '#3a3850', b: '#24202e',
    m: '#c9d1dc', M: '#8e98a8', g: '#7ff7d4',
    w: '#efe9dc', r: '#d9572b', R: '#ffd04a',
  }
}

const cache = new Map<string, Sheet>()
const SPEED: Record<SpriteState, number> = { idle: 520, walk: 150, work: 180, wave: 380, sleep: 1000, smoke: 420 }
/** Полный цикл затяжки, мс: под него подстроены клубы дыма. */
export const SMOKE_CYCLE_MS = 8 * 420

/** Лист кадров для персонажа: кадры идут слева направо. */
export function sheet(look: Look, state: SpriteState): Sheet {
  const key = `${look.kind}:${look.engine}:${look.seed}:${look.account}:${state}`
  const hit = cache.get(key)
  if (hit) return hit
  const frames = (look.kind === 'robot' ? robotFrames(state) : personFrames(state)).map(outlined)
  const h = frames[0].length, w = frames[0][0].length
  const canvas = document.createElement('canvas')
  canvas.width = w * frames.length
  canvas.height = h
  const ctx = canvas.getContext('2d')!
  const colors = palette(look)
  frames.forEach((g, i) => g.forEach((row, y) => row.forEach((ch, x) => {
    if (ch === '.') return
    ctx.fillStyle = colors[ch] ?? '#ff00ff'
    ctx.fillRect(i * w + x, y, 1, 1)
  })))
  const result = { url: canvas.toDataURL(), frames: frames.length, w, h, ms: SPEED[state] }
  cache.set(key, result)
  return result
}

export const PERSON_SIZE = { w: 13, h: 19 }
export const ROBOT_SIZE = { w: 11, h: 12 }
