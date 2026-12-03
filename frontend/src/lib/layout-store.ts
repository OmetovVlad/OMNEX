import { create } from 'zustand'
import { clampSize, normalizePanelSizes, PANEL_SPECS, type PanelKey, type PanelSizes } from './layout'

const STORAGE_KEY = 'layout:sizes:v1'
function savedSizes() {
  try { return normalizePanelSizes(JSON.parse(localStorage.getItem(STORAGE_KEY) || 'null')) }
  catch { return normalizePanelSizes(null) }
}

export const useLayout = create<{ sizes: PanelSizes }>(() => ({ sizes: savedSizes() }))
export function setPanelSize(key: PanelKey, value: number) {
  const size = clampSize(value, PANEL_SPECS[key])
  if (useLayout.getState().sizes[key] !== size) useLayout.setState((s) => ({ sizes: { ...s.sizes, [key]: size } }))
}
export function resetPanelSize(key: PanelKey) { setPanelSize(key, PANEL_SPECS[key].default); savePanelSizes() }
export function savePanelSizes() {
  try { localStorage.setItem(STORAGE_KEY, JSON.stringify(useLayout.getState().sizes)) } catch { /* Layout remains usable without storage. */ }
}
let timer: number | undefined
useLayout.subscribe(() => { clearTimeout(timer); timer = window.setTimeout(savePanelSizes, 150) })
window.addEventListener('pagehide', savePanelSizes)
