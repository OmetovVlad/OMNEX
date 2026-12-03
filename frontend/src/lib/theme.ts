import { tg } from './telegram'
import { PALETTE_KEYS, useMarketplace } from './marketplace'

export type ThemePref = 'system' | 'light' | 'dark' | `marketplace:${string}`
export type Theme = 'light' | 'dark'

const COLORS: Record<Theme, { bg: string; side: string }> = {
  dark: { bg: '#0e0f11', side: '#0a0b0d' },
  light: { bg: '#fafafa', side: '#f3f3f4' },
}

const media = window.matchMedia('(prefers-color-scheme: dark)')
const PREF_EVENT = 'theme-pref'

function installedTheme(pref: string | null) {
  if (!pref?.startsWith('marketplace:')) return undefined
  const entry = useMarketplace.getState().installed.find((item) => themePreference(item.repo) === pref)
  return entry?.manifest.type === 'theme' ? entry.manifest : undefined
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

export function applyTheme(animate = false) {
  const pref = getPref()
  const theme = effective(pref)
  const palette = installedTheme(pref)?.colors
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
  const bg = root.style.getPropertyValue('--color-bg') || COLORS[theme].bg
  const side = root.style.getPropertyValue('--color-side') || COLORS[theme].side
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
