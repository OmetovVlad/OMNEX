import { create } from 'zustand'

export const PALETTE_KEYS = ['bg', 'side', 'surface', 'surface2', 'line', 'fg', 'muted', 'faint', 'accent', 'accent-hi', 'on-accent'] as const
export type PackageKind = 'theme' | 'addon'
type Manifest = { name: string; description: string; version: string }
export type ThemeManifest = Manifest & { type: 'theme'; base: 'light' | 'dark'; colors: Record<typeof PALETTE_KEYS[number], string> }
type AddonManifest = Manifest & { type: 'addon'; actions: { label: string; text: string }[] }
export type MarketPackage = { repo: string; revision: string; manifest: ThemeManifest | AddonManifest }

const STORAGE = 'marketplace:v1'

function readInstalled(): MarketPackage[] {
  try {
    const stored = JSON.parse(localStorage.getItem(STORAGE) || '[]')
    return Array.isArray(stored) ? stored.filter((entry) => (
      typeof entry?.repo === 'string' && typeof entry.revision === 'string' && typeof entry.manifest?.name === 'string'
      && (entry.manifest.type === 'theme' ? entry.manifest.colors && ['light', 'dark'].includes(entry.manifest.base)
        : entry.manifest.type === 'addon' && Array.isArray(entry.manifest.actions))
    )) : []
  } catch { return [] }
}

export const useMarketplace = create<{ installed: MarketPackage[] }>(() => ({ installed: readInstalled() }))

function save(installed: MarketPackage[]) {
  localStorage.setItem(STORAGE, JSON.stringify(installed))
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
