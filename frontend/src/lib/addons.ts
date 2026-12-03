import { create } from 'zustand'
import { api } from '../api'
import { closeWindow, openWindow } from './windows'

/** Аддоны v2 живут на сервере: у них есть ключи, панель и MCP для агентов. См. backend/ADDONS.md. */
export type AddonSetting = { key: string; label: string; secret: boolean; required: boolean; placeholder: string; help: string; link: string }
export type AddonV2Manifest = {
  schema_version: 2
  type: 'addon'
  name: string
  description: string
  version: string
  actions: { label: string; text: string }[]
  settings: AddonSetting[]
  network: { origin: string; headers: Record<string, string> }[]
  mcp: { name: string; url: string; headers: Record<string, string> }[]
  panel?: { title: string; entry: string; icon: string; images: string[] }
}
export type AddonSettingsState = { configured: boolean; values: Record<string, string>; secrets: Record<string, boolean>; mcp: boolean }
export type ServerAddon = {
  repo: string
  commit: string
  revision: string
  manifest: AddonV2Manifest
  installed: number
  icon: string | null
  settings: AddonSettingsState
}

type State = { list: ServerAddon[]; loaded: boolean; settingsFor: string | null }
export const useAddons = create<State>(() => ({ list: [], loaded: false, settingsFor: null }))

const same = (a: string, b: string) => a.toLowerCase() === b.toLowerCase()
const repoPath = (repo: string) => repo.split('/').map(encodeURIComponent).join('/')
export const addonUrl = (repo: string, tail = '') => `/api/addons/${repoPath(repo)}${tail}`
export const findAddon = (repo: string) => useAddons.getState().list.find((a) => same(a.repo, repo))
export const addonTool = (repo: string) => `addon:${repo.toLowerCase()}` as const

function upsert(addon: ServerAddon) {
  const list = useAddons.getState().list
  const index = list.findIndex((a) => same(a.repo, addon.repo))
  useAddons.setState({ list: index < 0 ? [...list, addon] : list.map((a, i) => (i === index ? addon : a)) })
}

export async function loadAddons() {
  try {
    useAddons.setState({ list: await api<ServerAddon[]>('/api/addons'), loaded: true })
  } catch {
    useAddons.setState({ loaded: true })
  }
}

export async function installAddon(repo: string, commit: string) {
  const addon = await api<ServerAddon>('/api/addons', { method: 'POST', json: { repo, commit } })
  upsert(addon)
  return addon
}

export async function removeAddon(repo: string) {
  await api(addonUrl(repo), { method: 'DELETE' })
  useAddons.setState((s) => ({ list: s.list.filter((a) => !same(a.repo, repo)), settingsFor: s.settingsFor && same(s.settingsFor, repo) ? null : s.settingsFor }))
  closeWindow('addon-settings')
}

export async function saveAddonSettings(repo: string, values: Record<string, string | null>, mcp?: boolean) {
  const addon = await api<ServerAddon>(addonUrl(repo, '/settings'), { method: 'PUT', json: { values, mcp } })
  upsert(addon)
  return addon
}

export function openAddonSettings(repo: string) {
  useAddons.setState({ settingsFor: repo })
  openWindow('addon-settings')
}
