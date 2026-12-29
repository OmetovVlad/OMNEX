import { api } from '../api'
import { tg } from './telegram'
import { PALETTE_KEYS, themeGlow, themeMode, themePalette, useMarketplace, type FontSlot, type MarketPackage, type ThemeManifest, type ThemeStyle } from './marketplace'
import { readSynced, subscribeSynced, writeSynced } from './synced'
import { setThemeIcons } from './theme-icons'
import { parseLayout, useThemeLayout } from './theme-layout'

/** Режим — светлый, тёмный или как в системе; тема — OMNEX или установленная из Маркетплейса. Выбираются отдельно. */
export type ThemeMode = 'system' | 'light' | 'dark'
export type Theme = 'light' | 'dark'
export type ThemeId = 'omnex' | `marketplace:${string}`

const COLORS: Record<Theme, { bg: string; side: string }> = {
  dark: { bg: '#0e0f11', side: '#0a0b0d' },
  light: { bg: '#fafafa', side: '#f3f3f4' },
}

const media = window.matchMedia('(prefers-color-scheme: dark)')
const PREF_EVENT = 'theme-pref'
const THEME_KEY = 'theme'
const MODE_KEY = 'theme-mode'

// Тема и режим — общие для всех устройств (lib/synced.ts); index.html читает их кеш до отрисовки.
// Раньше светлая и тёмная были темами в ключе theme — теперь это режим (index.html переносит так же).
const legacy = readSynced(THEME_KEY)
if (legacy === 'light' || legacy === 'dark') {
  writeSynced(MODE_KEY, legacy)
  writeSynced(THEME_KEY, null)
}

function installedEntry(id: string | null) {
  if (!id?.startsWith('marketplace:')) return undefined
  const entry = useMarketplace.getState().installed.find((item) => themePreference(item.repo) === id)
  return entry?.manifest.type === 'theme' ? entry as MarketPackage & { manifest: ThemeManifest } : undefined
}

export function themePreference(repo: string): ThemeId {
  return `marketplace:${repo.toLowerCase()}`
}

export function getThemeId(): ThemeId {
  const id = readSynced(THEME_KEY)
  return installedEntry(id) ? id as ThemeId : 'omnex'
}

export function getMode(): ThemeMode {
  const mode = readSynced(MODE_KEY)
  return mode === 'light' || mode === 'dark' ? mode : 'system'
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

/** Режим, который выбрал пользователь, с «Системной», раскрытой в светлый или тёмный. */
export function wantedTheme(mode: ThemeMode = getMode()): Theme {
  return mode === 'system' ? systemTheme() : mode
}

/** Итоговый режим: если у темы нет палитры для выбранного, она остаётся в своей основе. */
export function effective(id: ThemeId = getThemeId(), mode: ThemeMode = getMode()): Theme {
  const manifest = installedEntry(id)?.manifest
  return manifest ? themeMode(manifest, wantedTheme(mode)) : wantedTheme(mode)
}

// ---------- стиль темы v2: скругления, плотность, тени ----------

/** Скругления Tailwind v4 (rem): тема умножает их на radius. rounded-full не меняется — круги остаются кругами. */
const RADII = { xs: 0.125, sm: 0.25, md: 0.375, lg: 0.5, xl: 0.75, '2xl': 1, '3xl': 1.5, '4xl': 2 } as const
const DENSITY = { compact: 0.22, default: 0.25, comfortable: 0.28 } as const

function applyStyle(root: HTMLElement, manifest: ThemeManifest | undefined, theme: Theme) {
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
  applyIslands(root, style, manifest ? themeGlow(manifest, theme) : [])
}

const HEX = /^#[0-9a-f]{6}$/i
const ISLAND_FLAGS = ['main', 'split', 'glass', 'outline'] as const

/** Островки и свечение: значения проверены сервером, но тема могла лежать в localStorage со старых версий. */
function applyIslands(root: HTMLElement, style: ThemeStyle | undefined, colors: string[]) {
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
  const glow = (Array.isArray(colors) ? colors : []).filter((color) => typeof color === 'string' && HEX.test(color)).slice(0, 3)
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
    .then(() => { if (installedEntry(getThemeId()) === entry) applyTheme() })
    .catch(() => { /* шрифт остаётся системным */ })
}

export function applyTheme(animate = false) {
  const id = getThemeId()
  const theme = effective(id)
  const entry = installedEntry(id)
  const manifest = entry?.manifest
  const palette = manifest ? themePalette(manifest, theme) : undefined
  const root = document.documentElement
  if (animate) {
    root.classList.add('theme-switching')
    setTimeout(() => root.classList.remove('theme-switching'), 250)
  }
  root.dataset.theme = theme
  root.toggleAttribute('data-custom-palette', !!palette)
  for (const key of PALETTE_KEYS) {
    const color = palette?.[key]
    if (typeof color === 'string' && /^#[0-9a-f]{6}$/i.test(color)) root.style.setProperty(`--color-${key}`, color)
    else root.style.removeProperty(`--color-${key}`)
  }
  const canvas = palette?.canvas
  if (typeof canvas === 'string' && HEX.test(canvas)) root.style.setProperty('--color-canvas', canvas)
  else root.style.removeProperty('--color-canvas')
  applyStyle(root, manifest, theme)
  applyFonts(root, entry)
  const v2 = manifest?.schema_version === 2 ? manifest : undefined
  setThemeIcons(v2?.icons ? entry?.assets?.icons : undefined)
  useThemeLayout.setState({ layout: v2?.layout ? parseLayout(v2.layout.areas) : null })
  applyChrome()
  watchChrome()
}

/** Цвета интерфейса браузера: адресная строка и нижние кнопки (theme-color), шапка и фон Telegram.
 *  Берём видимый фон страницы: на широком экране с островками — фон между панелями,
 *  на телефоне — фон чата. */
function applyChrome() {
  const root = document.documentElement
  const theme = effective(getThemeId())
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

let chromeWatched = false
/** Поворот телефона или изменение ширины окна включает и выключает островки (порог 768 px) —
 *  без этого цвета интерфейса браузера оставались от прежней ширины. */
function watchChrome() {
  if (chromeWatched) return
  chromeWatched = true
  window.matchMedia('(min-width: 768px)').addEventListener('change', applyChrome)
}

function changed() {
  applyTheme(true)
  window.dispatchEvent(new Event(PREF_EVENT))
}

export function setThemeId(id: ThemeId) {
  writeSynced(THEME_KEY, id === 'omnex' ? null : id)
  changed()
}

export function setMode(mode: ThemeMode) {
  writeSynced(MODE_KEY, mode === 'system' ? null : mode)
  changed()
}

/** Установленную тему обновили: перерисовать, если она выбрана. */
export function refreshTheme(repo: string) {
  if (getThemeId() === themePreference(repo)) changed()
}

let watching = false
/** Следим за сменой системной темы (и темы Telegram), пока выбран режим «Системная». */
export function watchSystemTheme(onChange: () => void) {
  if (watching) return
  watching = true
  const update = () => {
    if (getMode() === 'system') {
      applyTheme(true)
      window.dispatchEvent(new Event(PREF_EVENT))
      onChange()
    }
  }
  media.addEventListener('change', update)
  ;(tg as any)?.onEvent?.('themeChanged', update)
}

// Тему, режим или установленные темы поменяли на другом устройстве.
subscribeSynced([THEME_KEY, MODE_KEY, 'marketplace:v1'], changed)
