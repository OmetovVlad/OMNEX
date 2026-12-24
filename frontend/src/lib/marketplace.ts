import { create } from 'zustand'
import type { AddonV2Manifest } from './addons'
import { readSynced, subscribeSynced, writeSynced } from './synced'

export const PALETTE_KEYS = ['bg', 'side', 'surface', 'surface2', 'line', 'fg', 'muted', 'faint', 'accent', 'accent-hi', 'on-accent'] as const
/** canvas — фон между «островками» (style.islands); не обязателен и не входит в проверку контраста. */
export type Palette = Record<typeof PALETTE_KEYS[number], string> & { canvas?: string }
export type PackageKind = 'theme' | 'addon'
type Manifest = { schema_version?: 1; name: string; description: string; version: string }

/** Палитры встроенных тем — те же значения, что в index.css. Тема без colors наследует палитру своей основы. */
export const BASE_PALETTES: Record<'light' | 'dark', Palette> = {
  dark: { bg: '#0e0f11', side: '#0a0b0d', surface: '#141518', surface2: '#1c1e22', line: '#23262b', fg: '#f3f3f4', muted: '#8a8e96',
    faint: '#686c74', accent: '#f3f3f4', 'accent-hi': '#ffffff', 'on-accent': '#0e0f11' },
  light: { bg: '#fafafa', side: '#f3f3f4', surface: '#ffffff', surface2: '#ececee', line: '#e3e5e9', fg: '#16171a', muted: '#555a63',
    faint: '#7d828b', accent: '#1f2023', 'accent-hi': '#3a3c42', 'on-accent': '#ffffff' },
}

/** Островки: меню, чат и колонка инструментов — отдельные скруглённые панели с промежутками (от 768 px). */
export type ThemeIslands = { gap: number; radius: number; main: boolean; split: boolean; glass: boolean; outline: boolean }
export type ThemeStyle = {
  radius: number; pills: boolean; shadows: 'default' | 'flat'; density: 'compact' | 'default' | 'comfortable'
  islands?: ThemeIslands
  /** До трёх цветов мягкого свечения фона и рамки поля ввода. */
  glow?: string[]
}
export type FontSlot = 'sans' | 'mono' | 'brand'
export type ThemeFont = { file: string; family: string[]; weight: string }
export type ThemeLayoutSpec = { areas: string[] }
export type ThemeMode = 'light' | 'dark'
/** Палитра темы для режима, который не совпадает с base: так тема бывает и светлой, и тёмной. */
export type ThemeVariant = { colors: Palette; glow?: string[] }
/** preview — путь к миниатюре в репозитории (PNG, JPEG или WebP), её показывает каталог. */
type ThemeV1Manifest = Manifest & { type: 'theme'; base: ThemeMode; colors: Palette; preview?: string }
/** Тема v2: ставится с коммита, может менять стиль, шрифты, раскладку и иконки. Всё, кроме base, необязательно. */
export type ThemeV2Manifest = Omit<Manifest, 'schema_version'> & {
  schema_version: 2
  type: 'theme'
  base: ThemeMode
  colors?: Palette
  variants?: Partial<Record<ThemeMode, ThemeVariant>>
  preview?: string
  style?: ThemeStyle
  fonts?: Partial<Record<FontSlot, ThemeFont>>
  layout?: ThemeLayoutSpec
  icons?: string
}
export type ThemeManifest = ThemeV1Manifest | ThemeV2Manifest
/** Иконка темы: фигуры с атрибутами из белого списка сервера (theme_assets.py). */
export type ThemeIcon = { width: number; height: number; node: [string, Record<string, string>][] }
export type ThemeAssets = { icons: Record<string, ThemeIcon>; fonts: FontSlot[] }
type AddonManifest = Manifest & { type: 'addon'; actions: { label: string; text: string }[] }
export type MarketPackage = { repo: string; revision: string; commit?: string; assets?: ThemeAssets; manifest: ThemeManifest | AddonManifest }
/** Ответ каталога: пакеты v2 приходят с коммитом, на котором их можно установить. */
export type RemotePackage = { repo: string; revision: string; commit?: string; assets?: ThemeAssets; manifest: ThemeManifest | AddonManifest | AddonV2Manifest }
export const isV2 = (manifest: RemotePackage['manifest']): manifest is AddonV2Manifest => manifest.schema_version === 2 && manifest.type === 'addon'

/** Есть ли у темы режим: base — всегда; другой — если есть variants для него или тема вообще без палитры
 *  (тогда она меняет только стиль и берёт палитры OMNEX). */
export function supportsMode(manifest: ThemeManifest, mode: ThemeMode) {
  return mode === manifest.base || (manifest.schema_version === 2 && (!!manifest.variants?.[mode] || (!manifest.colors && !manifest.variants)))
}

/** Режим, в котором тема покажется: выбранный, а если у темы его нет — её основа. */
export const themeMode = (manifest: ThemeManifest, wanted: ThemeMode): ThemeMode => supportsMode(manifest, wanted) ? wanted : manifest.base

/** Своя палитра темы для режима; undefined — палитра OMNEX. */
export function themePalette(manifest: ThemeManifest, mode: ThemeMode): Palette | undefined {
  if (mode === manifest.base) return manifest.colors
  return manifest.schema_version === 2 ? manifest.variants?.[mode]?.colors : undefined
}

export const themeColors = (manifest: ThemeManifest, mode: ThemeMode = manifest.base): Palette =>
  themePalette(manifest, themeMode(manifest, mode)) ?? BASE_PALETTES[themeMode(manifest, mode)]

export function themeGlow(manifest: ThemeManifest, mode: ThemeMode): string[] {
  if (manifest.schema_version !== 2) return []
  return (mode !== manifest.base ? manifest.variants?.[mode]?.glow : undefined) ?? manifest.style?.glow ?? []
}

export const packagePath = (repo: string) => repo.split('/').map(encodeURIComponent).join('/')

/** Миниатюра идёт через сервер OMNEX: браузер не ходит на GitHub, сервер пропускает только картинки. */
export function previewUrl(repo: string, path: string, ref = 'HEAD') {
  return `/api/marketplace/preview/${packagePath(repo)}?path=${encodeURIComponent(path)}&ref=${encodeURIComponent(ref)}`
}

/** Установленные темы и шаблоны — общие для всех устройств (lib/synced.ts). */
const STORAGE = 'marketplace:v1'

function validTheme(entry: any) {
  const manifest = entry.manifest
  if (!['light', 'dark'].includes(manifest.base)) return false
  if (manifest.schema_version !== 2) return !!manifest.colors
  return typeof entry.commit === 'string' && !!entry.assets && typeof entry.assets.icons === 'object' && Array.isArray(entry.assets.fonts)
}

function readInstalled(): MarketPackage[] {
  try {
    const stored = JSON.parse(readSynced(STORAGE) || '[]')
    return Array.isArray(stored) ? stored.filter((entry) => (
      typeof entry?.repo === 'string' && typeof entry.revision === 'string' && typeof entry.manifest?.name === 'string'
      && (entry.manifest.type === 'theme' ? validTheme(entry)
        : entry.manifest.type === 'addon' && Array.isArray(entry.manifest.actions))
    )) : []
  } catch { return [] }
}

export const useMarketplace = create<{ installed: MarketPackage[] }>(() => ({ installed: readInstalled() }))
subscribeSynced([STORAGE], () => useMarketplace.setState({ installed: readInstalled() }))

function save(installed: MarketPackage[]) {
  writeSynced(STORAGE, JSON.stringify(installed))
  useMarketplace.setState({ installed })
}

export function installPackage(pkg: MarketPackage) {
  const installed = useMarketplace.getState().installed
  const repo = pkg.repo.toLowerCase()
  save([...installed.filter((entry) => entry.repo.toLowerCase() !== repo), pkg])
}

export function removePackage(repo: string) {
  save(useMarketplace.getState().installed.filter((entry) => entry.repo.toLowerCase() !== repo.toLowerCase()))
}

export function githubRepoUrl(repo: string) {
  return `https://github.com/${repo.split('/').map(encodeURIComponent).join('/')}`
}
