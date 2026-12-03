/**
 * Живое окружение карты офиса: смена дня и ночи по местному времени, небо в окнах,
 * мигающие огоньки серверов, код на мониторах, пинги на карте мира, гирлянда и звёзды во дворе.
 * Рисуется в два canvas размером с карту поверх картинки, под персонажами.
 * Экраны оживают сильнее, когда в их зоне кто-то работает.
 */
import { memo, useEffect, useRef, useState, type CSSProperties } from 'react'
import { MAP, type MapZone } from '../lib/office-map'
import { STEAM_AT, analyzeScene, skyColor, sunAt, mix, type Scene } from '../lib/office-fx'

const FRAME_MS = 125
// В демо сутки проходят за две минуты, чтобы было видно смену дня и ночи.
const DEMO_DAY_MS = 120_000

let sceneCache: Promise<Scene> | null = null
function loadScene(): Promise<Scene> {
  sceneCache ??= new Promise((resolve, reject) => {
    const img = new Image()
    img.onload = () => {
      const c = document.createElement('canvas')
      c.width = img.naturalWidth
      c.height = img.naturalHeight
      const ctx = c.getContext('2d', { willReadFrequently: true })!
      ctx.drawImage(img, 0, 0)
      resolve(analyzeScene(ctx.getImageData(0, 0, c.width, c.height).data, c.width))
    }
    img.onerror = reject
    img.src = MAP.src
  })
  return sceneCache
}

/** Детерминированный «случай» от чисел: одинаков на всех экранах и не дёргается между кадрами. */
function rnd(a: number, b = 0, c = 0) {
  let h = Math.imul(a ^ 0x9e3779b9, 0x85ebca6b) ^ Math.imul(b + 0x632be5ab, 0xc2b2ae35) ^ Math.imul(c + 0x27d4eb2f, 0x165667b1)
  h = Math.imul(h ^ (h >>> 15), 0x2c1b3c6d)
  h = Math.imul(h ^ (h >>> 12), 0x297a2d39)
  return ((h ^ (h >>> 15)) >>> 0) / 4294967296
}

function hourNow(demo: boolean) {
  if (demo) return ((Date.now() % DEMO_DAY_MS) / DEMO_DAY_MS) * 24
  const d = new Date()
  return d.getHours() + d.getMinutes() / 60 + d.getSeconds() / 3600
}

const reducedMotion = () => window.matchMedia?.('(prefers-reduced-motion: reduce)').matches

const CODE = ['#8be9fd', '#ffb86c', '#c3e88d', '#ff79c6', '#e9e4ff']

export const OfficeFx = memo(function OfficeFx({ busy, demo }: { busy: Partial<Record<MapZone, number>>; demo: boolean }) {
  const still = useRef<HTMLCanvasElement>(null)
  const live = useRef<HTMLCanvasElement>(null)
  const [scene, setScene] = useState<Scene | null>(null)
  const [hour, setHour] = useState(() => hourNow(demo))
  const busyRef = useRef(busy)
  busyRef.current = busy

  useEffect(() => { loadScene().then(setScene).catch(() => {}) }, [])

  // Час суток: раз в 20 с (в демо — чаще, там сутки за две минуты)
  useEffect(() => {
    setHour(hourNow(demo))
    const timer = setInterval(() => setHour(hourNow(demo)), demo ? 500 : 20_000)
    return () => clearInterval(timer)
  }, [demo])
  const sun = sunAt(hour)

  // Неподвижный слой: небо в окнах и над двором — перерисовывается со сменой времени суток
  useEffect(() => {
    const ctx = still.current?.getContext('2d')
    if (!ctx || !scene) return
    const img = ctx.createImageData(MAP.w, MAP.h)
    const put = (x: number, y: number, rgb: number[], a = 255) => {
      const i = (y * MAP.w + x) * 4
      img.data[i] = rgb[0]; img.data[i + 1] = rgb[1]; img.data[i + 2] = rgb[2]; img.data[i + 3] = a
    }
    for (const g of scene.glass) {
      const { rgb, k } = skyColor((g.pt[1] - 10) / 15, sun)
      if (k > 0.02) put(g.pt[0], g.pt[1], mix(g.rgb, rgb, g.light ? Math.min(1, k * 1.1) : k))
    }
    for (const g of scene.sky) {
      const { rgb, k } = skyColor(g.pt[1] / 12, sun)
      if (k > 0.02) put(g.pt[0], g.pt[1], mix(g.rgb, rgb, k))
    }
    ctx.putImageData(img, 0, 0)
  }, [scene, sun.day, sun.dusk])

  // Живой слой: ~8 кадров в секунду, пауза на скрытой вкладке
  useEffect(() => {
    const ctx = live.current?.getContext('2d')
    if (!ctx || !scene) return
    let frame = 0
    const pings: { x: number; y: number; born: number }[] = []
    const draw = () => {
      if (document.hidden) return
      const f = frame++
      const b = busyRef.current
      const night = sunAt(hourNow(demo)).night
      ctx.clearRect(0, 0, MAP.w, MAP.h)
      const px = (x: number, y: number, color: string, alpha = 1) => {
        ctx.globalAlpha = alpha
        ctx.fillStyle = color
        ctx.fillRect(x, y, 1, 1)
      }

      // Серверные стойки: огоньки мигают, под нагрузкой — чаще
      const busyServer = (b.terminal ?? 0) > 0
      scene.leds.forEach(([x, y], i) => {
        const period = busyServer ? 1 + Math.floor(rnd(i) * 3) : 4 + Math.floor(rnd(i) * 14)
        const on = rnd(i, Math.floor((f + i * 3) / period)) > (busyServer ? 0.45 : 0.3)
        const color = i % 11 === 0 ? '#ffc65a' : i % 17 === 0 ? '#5ad1ff' : '#a8ff8a'
        px(x, y, on ? color : '#183020')
      })

      // Мониторы на рабочих местах: строки кода, пока за столами работают
      scene.desks.forEach((screen, s) => {
        if (!screen.length) return
        const active = (b.desk ?? 0) > s
        const x0 = Math.min(...screen.map((p) => p[0]))
        const y0 = Math.min(...screen.map((p) => p[1]))
        const scroll = Math.floor(f / 2) + s * 7
        for (const [x, y] of screen) {
          if (!active) {
            // Заставка: по экрану медленно ползёт светлая полоса
            if ((y - y0) === Math.floor(f / 4) % 16) px(x, y, '#9d8cff', 0.35)
            continue
          }
          const r = y - y0 + scroll
          let color = '#1b1440'
          if (r % 2 === 0) {
            const line = Math.floor(r / 2)
            const indent = Math.floor(rnd(line, s, 1) * 3) * 2
            const len = 3 + Math.floor(rnd(line, s, 2) * 12)
            const col = x - x0
            if (col >= indent && col < indent + len) color = CODE[Math.floor(rnd(line, s, 3) * CODE.length)]
          }
          px(x, y, color)
        }
      })

      // Терминал в серверной: бегущие зелёные строки или мигающий курсор
      if (scene.terminal.length) {
        const x0 = Math.min(...scene.terminal.map((p) => p[0]))
        const y1 = Math.max(...scene.terminal.map((p) => p[1]))
        if (busyServer) {
          for (const [x, y] of scene.terminal) {
            const r = y + f
            const on = r % 2 === 0 && x - x0 < 2 + Math.floor(rnd(Math.floor(r / 2), 9) * 9)
            px(x, y, on ? '#b6ff9e' : '#0d2a12')
          }
        } else if (Math.floor(f / 4) % 2 === 0) px(x0 + 1, y1, '#eaffe0')
      }

      // Карта мира: вспыхивают пинги, когда кто-то в интернете — чаще
      const busyWeb = (b.web ?? 0) > 0
      if (scene.land.length && rnd(f, 77) < (busyWeb ? 0.45 : 0.12)) {
        const [x, y] = scene.land[Math.floor(rnd(f, 78) * scene.land.length)]
        pings.push({ x, y, born: f })
      }
      for (let i = pings.length - 1; i >= 0; i--) {
        const p = pings[i], age = f - p.born
        if (age > 10) { pings.splice(i, 1); continue }
        const fade = 1 - age / 10
        px(p.x, p.y, '#fff3a0', fade)
        if (age > 1) {
          const r = Math.min(3, Math.floor(age / 2))
          for (const [dx, dy] of [[r, 0], [-r, 0], [0, r], [0, -r]]) px(p.x + dx, p.y + dy, '#ff6a5a', fade * 0.8)
        }
      }

      // Боковые экраны: столбики графиков
      scene.sides.forEach((screen, s) => {
        if (!screen.length) return
        const y1 = Math.max(...screen.map((p) => p[1]))
        const y0 = Math.min(...screen.map((p) => p[1]))
        const speed = busyWeb ? 0.5 : 0.18
        for (const [x, y] of screen) {
          if (x % 3 === 2) continue
          const col = Math.floor(x / 3)
          const h = (Math.sin(f * speed + col * 1.7 + s) * 0.5 + 0.5) * (y1 - y0) * 0.8 + 1
          if (y1 - y >= h) continue
          px(x, y, s ? '#ffb45f' : '#5fd3ff', 0.85)
        }
      })

      // Кофемашина: пар
      for (let k = 0; k < 3; k++) {
        const t = (f + k * 6) % 18
        px(STEAM_AT[0] + Math.round(Math.sin((f + k * 5) / 3)), STEAM_AT[1] - Math.floor(t / 2), '#f3efe8', 0.55 * (1 - t / 18))
      }

      // Двор: гирлянда переливается, ночью мерцают звёзды
      scene.yardLights.forEach(([x, y], i) => {
        const glow = rnd(i, Math.floor((f + i) / 5))
        if (glow > 0.7) px(x, y, '#fff6c8', 0.9)
        else if (glow < 0.15) px(x, y, '#7a3d22', 0.6)
      })
      if (night > 0.2) {
        scene.stars.forEach(([x, y], i) => {
          const tw = rnd(i, Math.floor((f + i * 2) / 6))
          px(x, y, '#ffffff', night * (0.35 + tw * 0.65))
        })
        // Огни города в окнах: ночью некоторые гаснут и загораются
        scene.glass.forEach((g, i) => {
          if (g.light && rnd(i, Math.floor((f + i) / 40), 5) < 0.18) px(g.pt[0], g.pt[1], '#2a2050', night)
        })
      }
      ctx.globalAlpha = 1
    }
    draw()
    if (reducedMotion()) return
    const timer = setInterval(draw, FRAME_MS)
    return () => clearInterval(timer)
  }, [scene, demo])

  const tint = {
    '--day': sun.day.toFixed(3),
    '--dusk': sun.dusk.toFixed(3),
    '--night': sun.night.toFixed(3),
  } as CSSProperties
  return (
    <>
      {/* Свет суток — прямо в карте (без обёртки), чтобы смешивание цветов действовало на картинку */}
      <i className="office-light is-day" style={tint} />
      <i className="office-light is-dusk" style={tint} />
      <i className="office-light is-night" style={tint} />
      <canvas ref={still} width={MAP.w} height={MAP.h} className="office-fx" />
      <canvas ref={live} width={MAP.w} height={MAP.h} className="office-fx" />
    </>
  )
})
