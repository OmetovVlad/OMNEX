import { ChevronLeft, Maximize2, Minimize2, X } from '../lib/icons'
import { useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { focusWindow, mountWindow, resetWindow, setWindowRect, toggleMaximize, unmountWindow, useWindows, type Rect } from '../lib/windows'
import { isMobile, Sheet } from './Sheet'

const MARGIN = 8 // отступ развёрнутого окна от краёв экрана
const KEEP = 120 // сколько окна всегда остаётся на экране по горизонтали
const HEADER = 44

type Edge = { n?: boolean; s?: boolean; e?: boolean; w?: boolean }
const EDGES: [string, Edge][] = [
  ['n', { n: true }], ['s', { s: true }], ['e', { e: true }], ['w', { w: true }],
  ['ne', { n: true, e: true }], ['nw', { n: true, w: true }], ['se', { s: true, e: true }], ['sw', { s: true, w: true }],
]

function useViewport() {
  const [size, setSize] = useState(() => ({ w: window.innerWidth, h: window.innerHeight }))
  useEffect(() => {
    const onResize = () => setSize({ w: window.innerWidth, h: window.innerHeight })
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [])
  return size
}

/** Окно не уходит за экран: шапка всегда достижима, размер не больше экрана. */
function clampRect(r: Rect, vw: number, vh: number, min: { w: number; h: number }): Rect {
  const w = Math.max(Math.min(min.w, vw - 2 * MARGIN), Math.min(r.w, vw - 2 * MARGIN))
  const h = Math.max(Math.min(min.h, vh - 2 * MARGIN), Math.min(r.h, vh - 2 * MARGIN))
  const x = Math.min(Math.max(r.x, KEEP - w), vw - KEEP)
  const y = Math.min(Math.max(r.y, 0), vh - HEADER)
  return { x: Math.round(x), y: Math.round(y), w: Math.round(w), h: Math.round(h) }
}

/**
 * Плавающее окно: перетаскивается за шапку, меняет размер за любой край и угол,
 * двойной щелчок по шапке разворачивает. Фон не блокируется — можно работать с чатом.
 * На телефоне окна нет: нижняя шторка (mobile="sheet") или весь экран (mobile="full").
 */
export function Window({ id, title, subtitle, icon, actions, onClose, onBack, children, size, min = { w: 380, h: 260 }, mobile = 'full' }: {
  id: string
  title: ReactNode
  subtitle?: ReactNode
  icon?: ReactNode
  actions?: ReactNode
  onClose: () => void
  onBack?: () => void
  children: ReactNode
  size: { w: number; h: number }
  min?: { w: number; h: number }
  mobile?: 'sheet' | 'full'
}) {
  const [phone] = useState(isMobile)
  const titleId = useId()
  const box = useRef<HTMLDivElement>(null)
  const vp = useViewport()
  const index = useWindows((s) => s.order.indexOf(id))
  const active = useWindows((s) => s.order[s.order.length - 1] === id)
  const saved = useWindows((s) => s.rects[id])
  const maximized = useWindows((s) => !!s.max[id])
  const flash = useWindows((s) => s.flash[id] || 0)
  const [cascade] = useState(() => useWindows.getState().order.filter((x) => x !== id).length)
  const drag = useRef<{ pointer: number; x: number; y: number; start: Rect; edge: Edge | null } | null>(null)
  const [dragging, setDragging] = useState<string | null>(null)

  useLayoutEffect(() => {
    mountWindow(id)
    const previous = document.activeElement as HTMLElement | null
    box.current?.focus({ preventScroll: true })
    return () => {
      unmountWindow(id)
      if (previous?.isConnected && !document.querySelector('.app-window:focus-within')) previous.focus({ preventScroll: true })
    }
  }, [id])

  // Повторное открытие уже открытого окна: поднять, сфокусировать и коротко подсветить.
  const [pulse, setPulse] = useState(false)
  useEffect(() => {
    if (!flash) return
    box.current?.focus({ preventScroll: true })
    setPulse(true)
    const t = window.setTimeout(() => setPulse(false), 650)
    return () => clearTimeout(t)
  }, [flash])

  useEffect(() => {
    if (!dragging) return
    const cls = `window-${dragging}`
    document.documentElement.classList.add('window-dragging', cls)
    return () => document.documentElement.classList.remove('window-dragging', cls)
  }, [dragging])

  const fallback = { w: size.w, h: size.h, x: (vp.w - size.w) / 2 + cascade * 28, y: Math.max(MARGIN, (vp.h - size.h) / 2 - 40) + cascade * 28 }
  // Первое место окна запоминаем сразу: если содержимое пересоздастся (сменился проект), окно не прыгнет.
  useEffect(() => {
    if (!phone && !useWindows.getState().rects[id]) setWindowRect(id, clampRect(fallback, vp.w, vp.h, min))
  }, [id]) // eslint-disable-line react-hooks/exhaustive-deps

  const header = (
    <div className="flex shrink-0 items-center gap-1.5">
      {onBack && <button type="button" onClick={onBack} aria-label="Назад" className="window-btn -ml-1"><ChevronLeft size={18} /></button>}
      {icon && <span className="flex shrink-0 text-muted">{icon}</span>}
      <div className="min-w-0 flex-1">
        <h2 id={titleId} className="truncate text-[14px] font-semibold tracking-tight">{title}</h2>
        {subtitle && <div className="meta truncate leading-tight">{subtitle}</div>}
      </div>
      {actions}
      {!phone && <button type="button" onClick={() => toggleMaximize(id)} aria-label={maximized ? 'Восстановить размер' : 'Развернуть'} title={maximized ? 'Восстановить размер' : 'Развернуть'} className="window-btn">
        {maximized ? <Minimize2 size={14} /> : <Maximize2 size={14} />}
      </button>}
      <button type="button" onClick={onClose} aria-label="Закрыть" title="Закрыть (Esc)" className="window-btn -mr-1"><X size={17} /></button>
    </div>
  )

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key !== 'Escape' || e.defaultPrevented) return
    // Esc сначала закрывает то, что открыто внутри окна (меню, поиск), и только потом само окно.
    if ((e.target as HTMLElement).closest('[role="menu"], [role="listbox"], .explorer')) return
    e.stopPropagation()
    onClose()
  }

  if (phone) {
    const body = <div role="dialog" aria-modal="true" aria-labelledby={titleId} className="flex min-h-0 flex-1 flex-col" onKeyDown={onKeyDown}>
      <div className="px-4 pt-1 pb-3">{header}</div>
      {children}
    </div>
    if (mobile === 'sheet') return <Sheet onClose={onClose} layer="z-50">{body}</Sheet>
    return createPortal(
      <div className="safe-x fixed inset-0 z-50 flex flex-col bg-surface pt-[max(0.5rem,var(--sat))] pb-[var(--sab)]">{body}</div>,
      document.body,
    )
  }

  const rect = maximized
    ? { x: MARGIN, y: MARGIN, w: vp.w - 2 * MARGIN, h: vp.h - 2 * MARGIN }
    : clampRect(saved || fallback, vp.w, vp.h, min)

  const start = (e: React.PointerEvent, edge: Edge | null, kind: string) => {
    if (e.button !== 0 || !e.isPrimary) return
    if (!edge && (e.target as HTMLElement).closest('button, a, input, select, textarea, [role="tab"]')) return
    e.preventDefault()
    e.currentTarget.setPointerCapture(e.pointerId)
    let from = rect
    if (maximized && !edge) {
      // Тянем развёрнутое окно — оно возвращается к обычному размеру прямо под курсором.
      const normal = clampRect(saved || fallback, vp.w, vp.h, min)
      const ratio = (e.clientX - rect.x) / rect.w
      from = { ...normal, x: e.clientX - normal.w * ratio, y: e.clientY - 18 }
      toggleMaximize(id)
      setWindowRect(id, from)
    } else if (maximized) return
    drag.current = { pointer: e.pointerId, x: e.clientX, y: e.clientY, start: from, edge }
    setDragging(kind)
  }
  const move = (e: React.PointerEvent) => {
    const d = drag.current
    if (!d || d.pointer !== e.pointerId) return
    const dx = e.clientX - d.x, dy = e.clientY - d.y
    const r = { ...d.start }
    if (!d.edge) { r.x += dx; r.y += dy }
    else {
      const mw = Math.min(min.w, vp.w - 2 * MARGIN), mh = Math.min(min.h, vp.h - 2 * MARGIN)
      if (d.edge.e) r.w = Math.max(mw, Math.min(d.start.w + dx, vp.w - d.start.x - MARGIN / 2))
      if (d.edge.s) r.h = Math.max(mh, Math.min(d.start.h + dy, vp.h - d.start.y - MARGIN / 2))
      if (d.edge.w) { const w = Math.max(mw, Math.min(d.start.w - dx, d.start.x + d.start.w)); r.x = d.start.x + d.start.w - w; r.w = w }
      if (d.edge.n) { const h = Math.max(mh, Math.min(d.start.h - dy, d.start.y + d.start.h)); r.y = d.start.y + d.start.h - h; r.h = h }
    }
    setWindowRect(id, clampRect(r, vp.w, vp.h, min))
  }
  const end = (e: React.PointerEvent) => {
    const d = drag.current
    if (!d || d.pointer !== e.pointerId) return
    drag.current = null
    if (e.currentTarget.hasPointerCapture(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId)
    setDragging(null)
  }
  const handlers = { onPointerMove: move, onPointerUp: end, onPointerCancel: end }

  return createPortal(
    <div ref={box} role="dialog" aria-modal="false" aria-labelledby={titleId} tabIndex={-1}
      className={`app-window ${active ? 'is-active' : ''} ${pulse ? 'is-flashing' : ''} ${maximized ? 'is-maximized' : ''}`}
      style={{ left: rect.x, top: rect.y, width: rect.w, height: rect.h, zIndex: 40 + Math.max(0, index) }}
      onPointerDownCapture={() => {
        focusWindow(id)
        // Клик по шапке не переносит фокус (там preventDefault) — фокусируем окно сами, чтобы работал Esc.
        if (!box.current?.contains(document.activeElement)) box.current?.focus({ preventScroll: true })
      }}
      onKeyDown={onKeyDown}>
      <div className="window-titlebar" onPointerDown={(e) => start(e, null, 'move')} {...handlers}
        onDoubleClick={(e) => { if (!(e.target as HTMLElement).closest('button')) toggleMaximize(id) }}>
        {header}
      </div>
      <div className="window-content flex min-h-0 flex-1 flex-col">{children}</div>
      {!maximized && EDGES.map(([name, edge]) => (
        <div key={name} aria-hidden="true" className={`window-edge window-edge-${name}`}
          onPointerDown={(e) => start(e, edge, `resize-${name}`)} {...handlers}
          onDoubleClick={() => resetWindow(id)} />
      ))}
    </div>,
    document.body,
  )
}

/** Прокручиваемое тело окна с обычными полями. */
export function WindowBody({ children, className = '' }: { children: ReactNode; className?: string }) {
  return <div className={`min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 pb-5 md:px-5 ${className}`}>{children}</div>
}
