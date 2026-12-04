import { api } from '../api'
import { tg } from './telegram'
import { PALETTE_KEYS, useMarketplace, type FontSlot, type MarketPackage, type ThemeManifest, type ThemeStyle } from './marketplace'
import { setThemeIcons } from './theme-icons'
import { parseLayout, useThemeLayout } from './theme-layout'

export type ThemePref = 'system' | 'light' | 'dark' | `marketplace:${string}`
export type Theme = 'light' | 'dark'

const COLORS: Record<Theme, { bg: string; side: string }> = {
  dark: { bg: '#0e0f11', side: '#0a0b0d' },
  light: { bg: '#fafafa', side: '#f3f3f4' },
}

const media = window.matchMedia('(prefers-color-scheme: dark)')
const PREF_EVENT = 'theme-pref'

function installedEntry(pref: string | null) {
  if (!pref?.startsWith('marketplace:')) return undefined
  const entry = useMarketplace.getState().installed.find((item) => themePreference(item.repo) === pref)
  return entry?.manifest.type === 'theme' ? entry as MarketPackage & { manifest: ThemeManifest } : undefined
}

function installedTheme(pref: string | null) {
  return installedEntry(pref)?.manifest
}

export function themePreference(repo: string): ThemePref {
  return `marketplace:${repo.toLowerCase()}`
}

export function getPref(): ThemePref {
  const v = localStorage.getItem('theme')
  return v === 'light' || v === 'dark' || installedTheme(v) ? v as ThemePref : 'system'
}

export function subscribeTheme(listener: () => void) {
  window.addEventListener(PREF_EVENT, listener)
  return () => window.removeEventListener(PREF_EVENT, listener)
}

/** «Системная»: в Telegram — тема Telegram, иначе — тема телефона/ПК. */
export function systemTheme(): Theme {
  const scheme = (tg as any)?.colorScheme
  if (scheme === 'light' || scheme === 'dark') return scheme
  return media.matches ? 'dark' : 'light'
}

export function effective(pref: ThemePref = getPref()): Theme {
  return pref === 'light' || pref === 'dark' ? pref : installedTheme(pref)?.base ?? systemTheme()
}

// ---------- стиль темы v2: скругления, плотность, тени ----------

/** Скругления Tailwind v4 (rem): тема умножает их на radius. rounded-full не меняется — круги остаются кругами. */
const RADII = { xs: 0.125, sm: 0.25, md: 0.375, lg: 0.5, xl: 0.75, '2xl': 1, '3xl': 1.5, '4xl': 2 } as const
const DENSITY = { compact: 0.22, default: 0.25, comfortable: 0.28 } as const

function applyStyle(root: HTMLElement, manifest: ThemeManifest | undefined) {
  const style = manifest?.schema_version === 2 ? manifest.style : undefined
  const radius = typeof style?.radius === 'number' && style.radius >= 0 && style.radius <= 2 ? style.radius : 1
  for (const [key, rem] of Object.entries(RADII)) {
    if (radius === 1) root.style.removeProperty(`--radius-${key}`)
    else root.style.setProperty(`--radius-${key}`, `${+(rem * radius).toFixed(4)}rem`)
  }
  if (radius === 1) root.style.removeProperty('--radius-scale')
  else root.style.setProperty('--radius-scale', String(radius))
  // Главные кнопки и вкладки — «таблетки»; без них берут обычное скругление темы.
  if (style?.pills === false) root.style.setProperty('--radius-pill', `${+(RADII.lg * radius).toFixed(4)}rem`)
  else root.style.removeProperty('--radius-pill')
  const density = style?.density && style.density in DENSITY ? DENSITY[style.density] : DENSITY.default
  if (density === DENSITY.default) root.style.removeProperty('--spacing')
  else root.style.setProperty('--spacing', `${density}rem`)
  if (style?.shadows === 'flat') root.dataset.shadows = 'flat'
  else delete root.dataset.shadows
  applyIslands(root, style)
}

const HEX = /^#[0-9a-f]{6}$/i
const ISLAND_FLAGS = ['main', 'split', 'glass', 'outline'] as const

/** Островки и свечение: значения проверены сервером, но тема могла лежать в localStorage со старых версий. */
function applyIslands(root: HTMLElement, style: ThemeStyle | undefined) {
  const islands = style?.islands
  const gap = Number(islands?.gap)
  const radius = Number(islands?.radius)
  if (islands && gap >= 4 && gap <= 24 && radius >= 0 && radius <= 40) {
    root.dataset.islands = ''
    root.style.setProperty('--island-gap', `${Math.round(gap)}px`)
    root.style.setProperty('--island-radius', `${Math.round(radius)}px`)
    for (const flag of ISLAND_FLAGS) {
      if (islands[flag] === true) root.dataset[`island${flag[0].toUpperCase()}${flag.slice(1)}`] = ''
      else delete root.dataset[`island${flag[0].toUpperCase()}${flag.slice(1)}`]
    }
  } else {
    delete root.dataset.islands
    for (const flag of ISLAND_FLAGS) delete root.dataset[`island${flag[0].toUpperCase()}${flag.slice(1)}`]
    root.style.removeProperty('--island-gap')
    root.style.removeProperty('--island-radius')
  }
  const glow = (Array.isArray(style?.glow) ? style.glow : []).filter((color) => typeof color === 'string' && HEX.test(color)).slice(0, 3)
  if (glow.length) {
    root.dataset.glow = ''
    // Меньше трёх цветов — повторяем последний: градиентам нужны все три переменные.
    for (let i = 0; i < 3; i++) root.style.setProperty(`--glow-${i + 1}`, glow[Math.min(i, glow.length - 1)])
  } else {
    delete root.dataset.glow
    for (let i = 1; i <= 3; i++) root.style.removeProperty(`--glow-${i}`)
  }
}

// ---------- шрифты темы v2 ----------

const FONT_STACKS: Record<FontSlot, string> = {
  sans: "ui-sans-serif, system-ui, -apple-system, 'Segoe UI', Roboto, Arial, sans-serif",
  mono: "ui-monospace, 'Cascadia Code', 'SF Mono', Consolas, monospace",
  brand: 'ui-sans-serif, system-ui, sans-serif',
}
const FONT_NAME = /^[A-Za-z0-9][A-Za-z0-9 -]{0,39}$/
const WEIGHT = /^[1-9]00(?: [1-9]00)?$/
let themeFaces: FontFace[] = []
let restoring: string | null = null

/** URL шрифта темы: файлы лежат на сервере по коммиту и раздаются без входа (theme_assets.py). */
export function themeFontUrl(repo: string, commit: string, slot: FontSlot) {
  return `/api/theme-assets/${repo.split('/').map(encodeURIComponent).join('/')}/${commit}/${slot}.woff2`
}

function applyFonts(root: HTMLElement, entry: (MarketPackage & { manifest: ThemeManifest }) | undefined) {
  for (const face of themeFaces) document.fonts.delete(face)
  themeFaces = []
  const manifest = entry?.manifest
  const fonts = manifest?.schema_version === 2 ? manifest.fonts : undefined
  for (const slot of ['sans', 'mono', 'brand'] as const) {
    const font = fonts?.[slot]
    const families = (font?.family ?? []).filter((name) => FONT_NAME.test(name)).map((name) => `'${name}'`)
    if (font?.file && entry?.commit && entry.assets?.fonts.includes(slot)) {
      const family = `Omnex Theme ${slot}`
      const face = new FontFace(family, `url(${themeFontUrl(entry.repo, entry.commit, slot)}) format('woff2')`,
        { weight: WEIGHT.test(font.weight) ? font.weight : '400', display: 'swap' })
      document.fonts.add(face)
      themeFaces.push(face)
      face.load().catch(() => restoreAssets(entry))
      families.unshift(`'${family}'`)
    }
    if (families.length) root.style.setProperty(`--font-${slot}`, `${families.join(', ')}, ${FONT_STACKS[slot]}`)
    else root.style.removeProperty(`--font-${slot}`)
  }
}

/** Кеш сервера очистили (переустановка, другой диск) — один раз за сессию скачиваем файлы темы заново. */
function restoreAssets(entry: MarketPackage) {
  const key = `${entry.repo}@${entry.commit}`
  if (!entry.commit || restoring === key) return
  restoring = key
  const path = entry.repo.split('/').map(encodeURIComponent).join('/')
  api(`/api/marketplace/theme-assets/${path}`, { method: 'POST', json: { commit: entry.commit } })
    .then(() => { if (installedEntry(getPref()) === entry) applyTheme() })
    .catch(() => { /* шрифт остаётся системным */ })
}

export function applyTheme(animate = false) {
  const pref = getPref()
  const theme = effective(pref)
  const entry = installedEntry(pref)
  const manifest = entry?.manifest
  const palette = manifest?.colors
  const root = document.documentElement
  if (animate) {
    root.classList.add('theme-switching')
    setTimeout(() => root.classList.remove('theme-switching'), 250)
  }
  root.dataset.theme = theme
  for (const key of PALETTE_KEYS) {
    const color = palette?.[key]
    if (typeof color === 'string' && /^#[0-9a-f]{6}$/i.test(color)) root.style.setProperty(`--color-${key}`, color)
    else root.style.removeProperty(`--color-${key}`)
  }
  const canvas = palette?.canvas
  if (typeof canvas === 'string' && HEX.test(canvas)) root.style.setProperty('--color-canvas', canvas)
  else root.style.removeProperty('--color-canvas')
  applyStyle(root, manifest)
  applyFonts(root, entry)
  const v2 = manifest?.schema_version === 2 ? manifest : undefined
  setThemeIcons(v2?.icons ? entry?.assets?.icons : undefined)
  useThemeLayout.setState({ layout: v2?.layout ? parseLayout(v2.layout.areas) : null })
  // Островки включаются от 768 px; в узком окне и в Telegram на телефоне края остаются цвета меню и чата.
  const islands = 'islands' in root.dataset && window.matchMedia('(min-width: 768px)').matches
  const canvasColor = islands ? root.style.getPropertyValue('--color-canvas') : ''
  const bg = canvasColor || root.style.getPropertyValue('--color-bg') || COLORS[theme].bg
  const side = canvasColor || root.style.getPropertyValue('--color-side') || COLORS[theme].side
  document.querySelector('meta[name="theme-color"]')?.setAttribute('content', bg)
  const w: any = tg
  if (w?.isVersionAtLeast?.('6.1')) {
    w.setHeaderColor?.(side)
    w.setBackgroundColor?.(bg)
  }
  if (w?.isVersionAtLeast?.('7.10')) w.setBottomBarColor?.(bg)
}

export function setPref(pref: ThemePref) {
  if (pref === 'system') localStorage.removeItem('theme')
  else localStorage.setItem('theme', pref)
  applyTheme(true)
  window.dispatchEvent(new Event(PREF_EVENT))
}

let watching = false
/** Следим за сменой системной темы (и темы Telegram), пока выбрана «Системная». */
export function watchSystemTheme(onChange: () => void) {
  if (watching) return
  watching = true
  const update = () => {
    if (getPref() === 'system') {
      applyTheme(true)
      onChange()
    }
  }
  media.addEventListener('change', update)
  ;(tg as any)?.onEvent?.('themeChanged', update)
}
