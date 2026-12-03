import { create } from 'zustand'

/**
 * Плавающие окна (как в Windows): несколько одновременно, но каждого вида — одно.
 * order — открытые окна снизу вверх (последнее активно); rects/max — геометрия, переживает перезагрузку.
 */
export type Rect = { x: number; y: number; w: number; h: number }
type State = {
  order: string[]
  open: Record<string, boolean>
  rects: Record<string, Rect>
  max: Record<string, boolean>
  flash: Record<string, number>
}

const STORAGE_KEY = 'windows:v1'
function saved(): Pick<State, 'rects' | 'max'> {
  try {
    const raw = JSON.parse(localStorage.getItem(STORAGE_KEY) || 'null')
    return { rects: raw?.rects && typeof raw.rects === 'object' ? raw.rects : {}, max: raw?.max && typeof raw.max === 'object' ? raw.max : {} }
  } catch { return { rects: {}, max: {} } }
}

export const useWindows = create<State>(() => ({ order: [], open: {}, flash: {}, ...saved() }))
const set = useWindows.setState
const get = useWindows.getState

function persist() {
  const { rects, max } = get()
  try { localStorage.setItem(STORAGE_KEY, JSON.stringify({ rects, max })) } catch { /* окна работают и без хранилища */ }
}
let timer: number | undefined
const persistSoon = () => { clearTimeout(timer); timer = window.setTimeout(persist, 200) }
window.addEventListener('pagehide', persist)

const raise = (order: string[], id: string) => [...order.filter((x) => x !== id), id]

/** Открыть окно; если уже открыто — поднять наверх и мигнуть, второго экземпляра не будет. */
export function openWindow(id: string) {
  const s = get()
  set({ open: { ...s.open, [id]: true }, order: raise(s.order, id), flash: s.open[id] ? { ...s.flash, [id]: (s.flash[id] || 0) + 1 } : s.flash })
}
export function closeWindow(id: string) {
  const s = get()
  if (!s.open[id] && !s.order.includes(id)) return
  const open = { ...s.open }
  delete open[id]
  set({ open, order: s.order.filter((x) => x !== id) })
}
/** Окно, которое управляется своим флагом (например, accountsOpen), регистрируется при появлении. */
export function mountWindow(id: string) {
  const s = get()
  if (!s.order.includes(id)) set({ order: [...s.order, id] })
}
// Флаг open не трогаем: StrictMode в разработке размонтирует и монтирует заново, окно должно остаться.
export function unmountWindow(id: string) {
  const s = get()
  if (s.order.includes(id)) set({ order: s.order.filter((x) => x !== id) })
}
export function focusWindow(id: string) {
  const s = get()
  if (s.order[s.order.length - 1] !== id && s.order.includes(id)) set({ order: raise(s.order, id) })
}
export function setWindowRect(id: string, rect: Rect) {
  set((s) => ({ rects: { ...s.rects, [id]: rect } }))
  persistSoon()
}
export function toggleMaximize(id: string) {
  set((s) => ({ max: { ...s.max, [id]: !s.max[id] } }))
  persistSoon()
}
export function resetWindow(id: string) {
  set((s) => {
    const rects = { ...s.rects }
    const max = { ...s.max }
    delete rects[id]
    delete max[id]
    return { rects, max }
  })
  persistSoon()
}
