import { useEffect, useRef, useState } from 'react'
import { clampSize, resizedValue, type SizeLimits } from '../lib/layout'
import { savePanelSizes } from '../lib/layout-store'

/** Pointer capture keeps dragging reliable across previews, canvases and the panel edge. */
export function ResizeHandle({ label, value, min, max, onChange, onReset, edge = 'right', scale = 1, className = '' }: {
  label: string
  value: number
  min: number
  max: number
  onChange: (value: number) => void
  onReset: () => void
  edge?: 'left' | 'right' | 'top' | 'bottom'
  scale?: number
  className?: string
}) {
  const drag = useRef<{ origin: number; size: number; limits: SizeLimits; pointer: number } | null>(null)
  const [dragging, setDragging] = useState(false)
  const vertical = edge === 'left' || edge === 'right'
  // Ручка слева или сверху: тянем от элемента — он растёт.
  const direction = edge === 'left' || edge === 'top' ? -1 : 1
  const limits = { min, max: Math.max(min, max) }
  const effective = clampSize(value, limits)

  useEffect(() => {
    if (!dragging) return
    const cls = vertical ? 'resizing-columns' : 'resizing-rows'
    document.documentElement.classList.add(cls)
    return () => document.documentElement.classList.remove(cls)
  }, [dragging, vertical])

  const finish = (element: HTMLElement) => {
    const current = drag.current
    drag.current = null
    if (current && element.hasPointerCapture(current.pointer)) element.releasePointerCapture(current.pointer)
    setDragging(false)
    savePanelSizes()
  }

  return <div role="separator" tabIndex={0} aria-label={label} aria-orientation={vertical ? 'vertical' : 'horizontal'}
    aria-valuemin={Math.round(limits.min)} aria-valuemax={Math.round(limits.max)} aria-valuenow={effective} aria-valuetext={`${effective} пикселей`}
    title={`${label} · перетащите границу · двойной щелчок — сброс`}
    className={`layout-resizer resize-${edge} ${dragging ? 'is-dragging' : ''} ${className}`}
    onClick={(e) => e.stopPropagation()}
    onDoubleClick={(e) => { e.preventDefault(); e.stopPropagation(); onReset() }}
    onPointerDown={(e) => {
      if (e.button !== 0 || !e.isPrimary) return
      e.preventDefault()
      e.stopPropagation()
      e.currentTarget.focus({ preventScroll: true })
      e.currentTarget.setPointerCapture(e.pointerId)
      drag.current = { origin: vertical ? e.clientX : e.clientY, size: effective, limits, pointer: e.pointerId }
      setDragging(true)
    }}
    onPointerMove={(e) => {
      const current = drag.current
      if (!current || current.pointer !== e.pointerId) return
      onChange(resizedValue(current.size, (vertical ? e.clientX : e.clientY) - current.origin, direction, scale, current.limits))
    }}
    onPointerUp={(e) => { if (drag.current?.pointer === e.pointerId) finish(e.currentTarget) }}
    onPointerCancel={(e) => finish(e.currentTarget)}
    onLostPointerCapture={(e) => { if (drag.current) finish(e.currentTarget) }}
    onKeyDown={(e) => {
      const delta = (e.shiftKey ? 40 : 16) * direction
      let next: number | undefined
      if (e.key === 'Escape' && drag.current) { onChange(drag.current.size); finish(e.currentTarget) }
      else if (e.key === (vertical ? 'ArrowLeft' : 'ArrowUp')) next = effective - delta
      else if (e.key === (vertical ? 'ArrowRight' : 'ArrowDown')) next = effective + delta
      else if (e.key === 'Home') next = limits.min
      else if (e.key === 'End') next = limits.max
      else if (e.key === 'Enter') { onReset(); e.preventDefault(); e.stopPropagation(); return }
      else return
      e.preventDefault()
      e.stopPropagation()
      if (next !== undefined) onChange(clampSize(next, limits))
      savePanelSizes()
    }}
  />
}

/**
 * Уголок окна: тянет ширину и высоту сразу. Только для мыши и пера — с клавиатуры
 * размер меняется через края (ResizeHandle), поэтому уголок скрыт от экранного диктора.
 */
export function ResizeCorner({ side, width, height, scale = 1, onChange, onReset }: {
  side: 'left' | 'right'
  width: { value: number; min: number; max: number }
  height: { value: number; min: number; max: number }
  scale?: number
  onChange: (width: number, height: number) => void
  onReset: () => void
}) {
  const drag = useRef<{ x: number; y: number; w: number; h: number; pointer: number } | null>(null)
  const [dragging, setDragging] = useState(false)
  const wLimits = { min: width.min, max: Math.max(width.min, width.max) }
  const hLimits = { min: height.min, max: Math.max(height.min, height.max) }
  const cls = side === 'right' ? 'resizing-nwse' : 'resizing-nesw'

  useEffect(() => {
    if (!dragging) return
    document.documentElement.classList.add(cls)
    return () => document.documentElement.classList.remove(cls)
  }, [dragging, cls])

  const finish = (element: HTMLElement) => {
    const current = drag.current
    drag.current = null
    if (current && element.hasPointerCapture(current.pointer)) element.releasePointerCapture(current.pointer)
    setDragging(false)
    savePanelSizes()
  }

  return <div aria-hidden="true" title="Потяните, чтобы изменить размер · двойной щелчок — сброс"
    className={`layout-resizer resize-corner resize-corner-${side} ${dragging ? 'is-dragging' : ''}`}
    onClick={(e) => e.stopPropagation()}
    onDoubleClick={(e) => { e.preventDefault(); e.stopPropagation(); onReset() }}
    onPointerDown={(e) => {
      if (e.button !== 0 || !e.isPrimary) return
      e.preventDefault()
      e.stopPropagation()
      e.currentTarget.setPointerCapture(e.pointerId)
      drag.current = { x: e.clientX, y: e.clientY, w: clampSize(width.value, wLimits), h: clampSize(height.value, hLimits), pointer: e.pointerId }
      setDragging(true)
    }}
    onPointerMove={(e) => {
      const current = drag.current
      if (!current || current.pointer !== e.pointerId) return
      onChange(
        resizedValue(current.w, e.clientX - current.x, side === 'left' ? -1 : 1, scale, wLimits),
        resizedValue(current.h, e.clientY - current.y, 1, scale, hLimits),
      )
    }}
    onPointerUp={(e) => { if (drag.current?.pointer === e.pointerId) finish(e.currentTarget) }}
    onPointerCancel={(e) => finish(e.currentTarget)}
    onLostPointerCapture={(e) => { if (drag.current) finish(e.currentTarget) }}
  />
}
