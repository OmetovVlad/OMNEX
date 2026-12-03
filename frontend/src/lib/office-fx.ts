/**
 * Окружение «Офиса агентов»: время суток и разбор картинки карты на живые детали
 * (стёкла окон, небо двора, огоньки стоек, экраны). Детали ищутся по цветам пикселей
 * самой картинки, поэтому эффекты ложатся ровно на нарисованные предметы.
 */

export type Pt = [number, number]
export type Rgb = [number, number, number]

const smooth = (a: number, b: number, x: number) => {
  const t = Math.max(0, Math.min(1, (x - a) / (b - a)))
  return t * t * (3 - 2 * t)
}
const bell = (center: number, width: number, x: number) => Math.exp(-(((x - center) / width) ** 2))

/**
 * Свет по часам (0–24, местное время): day — дневной свет 0…1, dusk — тёплый свет
 * рассвета и заката 0…1, night — глубокая ночь 0…1 (звёзды, огни города).
 */
export function sunAt(hour: number) {
  const h = ((hour % 24) + 24) % 24
  const day = smooth(5.5, 8.5, h) * (1 - smooth(17.5, 20.5, h))
  const dusk = Math.max(bell(6.8, 1.1, h), bell(19.2, 1.3, h))
  const night = 1 - Math.max(day, smooth(4, 6.5, h) * (1 - smooth(19.5, 22.5, h)))
  return { day, dusk, night: Math.max(0, night) }
}

export function mix(a: Rgb, b: Rgb, k: number): Rgb {
  return [a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k, a[2] + (b[2] - a[2]) * k]
}

function hsv([r, g, b]: Rgb): [number, number, number] {
  const max = Math.max(r, g, b) / 255, min = Math.min(r, g, b) / 255, d = max - min
  let h = 0
  if (d) {
    if (max === r / 255) h = ((g - b) / 255 / d) % 6
    else if (max === g / 255) h = (b - r) / 255 / d + 2
    else h = (r - g) / 255 / d + 4
    h /= 6
    if (h < 0) h += 1
  }
  return [h, max ? d / max : 0, max]
}

// Где что лежит на карте 924×156 (координаты подобраны по картинке).
const WINDOWS: [number, number][] = [[204, 248], [300, 343], [388, 431], [480, 523], [572, 615], [668, 711], [756, 799], [847, 891]]
const WINDOW_Y: [number, number] = [10, 25]
const RACKS = { x0: 468, x1: 521, y0: 38, y1: 67 }
const DESK_SCREENS = [{ x0: 288, x1: 310, y0: 46, y1: 60 }, { x0: 329, x1: 352, y0: 46, y1: 58 }]
const WORLD = { x0: 576, x1: 611, y0: 37, y1: 59 }
const SIDE_SCREENS = [{ x0: 559, x1: 573, y0: 39, y1: 61 }, { x0: 613, x1: 627, y0: 39, y1: 57 }]
const TERMINAL = { x0: 531, x1: 541, y0: 51, y1: 56 }
const YARD_SKY = { x0: 4, x1: 170, y0: 0, y1: 10 }
const YARD_LIGHTS = { x0: 30, x1: 170, y0: 14, y1: 25 }
export const STEAM_AT: Pt = [234, 37] // кофемашина в лаунже

export type Glass = { pt: Pt; rgb: Rgb; light: boolean }
export type Scene = {
  glass: Glass[]        // стёкла окон здания: днём в них небо, ночью — город
  sky: Glass[]          // небо над двором
  stars: Pt[]
  leds: Pt[]            // огоньки серверных стоек
  desks: Pt[][]         // экраны мониторов на рабочих местах
  worldScreen: Pt[]     // большой экран с картой мира
  land: Pt[]            // материки на нём: здесь вспыхивают «пинги»
  sides: Pt[][]         // боковые экраны: столбики графиков
  terminal: Pt[]        // зелёный терминал в серверной
  yardLights: Pt[]      // гирлянда во дворе
}

type Box = { x0: number; x1: number; y0: number; y1: number }

/** Разобрать картинку карты (RGBA, ширина w) на живые детали. */
export function analyzeScene(data: Uint8ClampedArray, w: number): Scene {
  const at = (x: number, y: number): Rgb => {
    const i = (y * w + x) * 4
    return [data[i], data[i + 1], data[i + 2]]
  }
  const pick = (box: Box, test: (h: number, s: number, v: number) => boolean) => {
    const out: Pt[] = []
    for (let y = box.y0; y <= box.y1; y++) for (let x = box.x0; x <= box.x1; x++) {
      const [h, s, v] = hsv(at(x, y))
      if (test(h, s, v)) out.push([x, y])
    }
    return out
  }
  const glass: Glass[] = []
  for (const [x0, x1] of WINDOWS) {
    for (let y = WINDOW_Y[0]; y <= WINDOW_Y[1]; y++) for (let x = x0; x <= x1; x++) {
      const rgb = at(x, y)
      const [h, s, v] = hsv(rgb)
      const light = v > 0.55 && h > 0.03 && h < 0.18 // горящие окна города
      const pane = v > 0.22 && v < 0.8 && s > 0.25 && h > 0.6 && h < 0.86
      if (light || pane) glass.push({ pt: [x, y], rgb, light })
    }
  }
  const sky = pick(YARD_SKY, (_h, _s, v) => v < 0.32).map((pt) => ({ pt, rgb: at(pt[0], pt[1]), light: false }))
  // Звёзды — фиксированные точки неба (детерминированно, одинаково на всех экранах)
  const stars = sky.filter((_, i) => (i * 7919) % 97 === 0).map((g) => g.pt)
  const isGreen = (h: number, s: number, v: number) => h > 0.2 && h < 0.46 && s > 0.3 && v > 0.3
  const isScreen = (h: number, s: number, v: number) => h > 0.58 && h < 0.8 && s > 0.35 && v > 0.25
  return {
    glass, sky, stars,
    leds: pick(RACKS, isGreen),
    desks: DESK_SCREENS.map((b) => pick(b, isScreen)),
    worldScreen: pick(WORLD, (h, s, v) => isScreen(h, s, v) || isGreen(h, s, v)),
    land: pick(WORLD, (h, s, v) => h > 0.2 && h < 0.46 && s > 0.18 && v > 0.25),
    sides: SIDE_SCREENS.map((b) => pick(b, isScreen)),
    terminal: pick(TERMINAL, (h, s, v) => h > 0.15 && h < 0.42 && s > 0.35 && v > 0.45),
    yardLights: pick(YARD_LIGHTS, (h, s, v) => (h < 0.14 || h > 0.95) && s > 0.3 && v > 0.85),
  }
}

/** Цвет неба на высоте t (0 — верх окна, 1 — низ) при данном свете. */
export function skyColor(t: number, sun: { day: number; dusk: number }): { rgb: Rgb; k: number } {
  const day = mix([96, 160, 236], [178, 216, 250], t)
  const dusk = mix([116, 90, 178], [255, 150, 96], t)
  const weight = sun.day + sun.dusk
  const rgb = weight ? mix(day, dusk, sun.dusk / weight) : day
  return { rgb, k: Math.min(0.9, sun.day * 0.9 + sun.dusk * 0.7) }
}
