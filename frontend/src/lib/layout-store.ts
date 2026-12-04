import { create } from 'zustand'
import { clampSize, normalizePanelSizes, PANEL_SPECS, type PanelKey, type PanelSizes } from './layout'
import { readSynced, subscribeSynced, writeSynced } from './synced'

const STORAGE_KEY = 'layout:sizes:v1' // общая для всех устройств (lib/synced.ts)
function savedSizes() {
  try { return normalizePanelSizes(JSON.parse(readSynced(STORAGE_KEY) || 'null')) }
  catch { return normalizePanelSizes(null) }
}

export const useLayout = create<{ sizes: PanelSizes }>(() => ({ sizes: savedSizes() }))
export function setPanelSize(key: PanelKey, value: number) {
  const size = clampSize(value, PANEL_SPECS[key])
  if (useLayout.getState().sizes[key] !== size) useLayout.setState((s) => ({ sizes: { ...s.sizes, [key]: size } }))
}
export function resetPanelSize(key: PanelKey) { setPanelSize(key, PANEL_SPECS[key].default); savePanelSizes() }
export function savePanelSizes() {
  writeSynced(STORAGE_KEY, JSON.stringify(useLayout.getState().sizes))
}
let timer: number | undefined
useLayout.subscribe(() => { clearTimeout(timer); timer = window.setTimeout(savePanelSizes, 150) })
window.addEventListener('pagehide', savePanelSizes)
subscribeSynced([STORAGE_KEY], () => useLayout.setState({ sizes: savedSizes() }))
