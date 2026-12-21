export const PANEL_SPECS = {
  sidebar: { default: 290, min: 220, max: 480 },
  // Высоты для раскладок тем, где меню или панель стоят над или под основной областью.
  sidebarHeight: { default: 260, min: 140, max: 900 },
  panelHeight: { default: 360, min: 200, max: 1400 },
  explorerNav: { default: 182, min: 140, max: 360 },
  filePreview: { default: 420, min: 260, max: 1600 },
  browser: { default: 640, min: 320, max: 1600 },
  files: { default: 720, min: 320, max: 1600 },
  git: { default: 520, min: 320, max: 1600 },
  services: { default: 480, min: 320, max: 1600 },
  terminal: { default: 720, min: 320, max: 1600 },
  office: { default: 560, min: 360, max: 1600 },
  agents: { default: 480, min: 320, max: 1600 },
  addon: { default: 520, min: 320, max: 1600 },
  argus: { default: 440, min: 320, max: 1600 },
  content: { default: 768, min: 480, max: 1800 },
  fileDialogWidth: { default: 1152, min: 620, max: 2400 },
  fileDialogHeight: { default: 720, min: 360, max: 1800 },
} as const

export type PanelKey = keyof typeof PANEL_SPECS
export type PanelSizes = Record<PanelKey, number>
export type SizeLimits = { min: number; max: number }

export function clampSize(value: number, { min, max }: SizeLimits) {
  return Math.round(Math.max(min, Math.min(Math.max(min, max), Number.isFinite(value) ? value : min)))
}

export function normalizePanelSizes(value: unknown): PanelSizes {
  const saved = value && typeof value === 'object' ? value as Partial<PanelSizes> : {}
  return Object.fromEntries(Object.entries(PANEL_SPECS).map(([key, spec]) => {
    const candidate = saved[key as PanelKey]
    return [key, clampSize(typeof candidate === 'number' ? candidate : spec.default, spec)]
  })) as PanelSizes
}

export function resizedValue(start: number, delta: number, direction: number, scale: number, limits: SizeLimits) {
  return clampSize(start + delta * direction * scale, limits)
}
