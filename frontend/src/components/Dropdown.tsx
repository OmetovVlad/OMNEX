import { Check, ChevronDown } from '../lib/icons'
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode, type RefObject } from 'react'
import { createPortal } from 'react-dom'
import { Sheet, isMobile } from './Sheet'

type Side = 'top' | 'bottom' | 'auto'

/**
 * Выпадающее меню: на ПК — панель у кнопки, на телефоне — нижняя шторка.
 * Рисуется в body поверх всего, поэтому не обрезается прокручиваемыми окнами и модалками.
 */
export function Dropdown({
  anchor, onClose, children, side = 'auto', align = 'start', width, title,
}: {
  anchor: RefObject<HTMLElement | null>
  onClose: () => void
  children: ReactNode
  side?: Side
  align?: 'start' | 'end'
  width?: number | 'anchor' // ширина панели на ПК; 'anchor' — не уже кнопки
  title?: string // заголовок шторки на телефоне
}) {
  const mobile = isMobile()
  const [pos, setPos] = useState<React.CSSProperties | null>(null)
  const panel = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    window.addEventListener('resize', onClose)
    return () => {
      window.removeEventListener('keydown', onKey)
      window.removeEventListener('resize', onClose)
    }
  }, [onClose])

  useLayoutEffect(() => {
    if (mobile || !anchor.current) return
    const r = anchor.current.getBoundingClientRect()
    const gap = 6
    const below = window.innerHeight - r.bottom - gap - 8
    const above = r.top - gap - 8
    const up = side === 'top' || (side === 'auto' && below < 280 && above > below)
    const style: React.CSSProperties = { maxHeight: Math.max(160, up ? above : below) }
    if (up) style.bottom = window.innerHeight - r.top + gap
    else style.top = r.bottom + gap
    if (width === 'anchor') style.minWidth = r.width
    else if (width) style.width = width
    if (align === 'end') style.right = Math.max(8, window.innerWidth - r.right)
    else style.left = Math.max(8, Math.min(r.left, window.innerWidth - (typeof width === 'number' ? width : r.width) - 8))
    setPos(style)
  }, [mobile, anchor, side, align, width])

  if (mobile) {
    return createPortal(
      <Sheet onClose={onClose} layer="z-[70]">
        {title && <div className="px-4 pt-1 pb-2 text-[13px] font-medium text-muted">{title}</div>}
        {children}
      </Sheet>,
      document.body,
    )
  }
  return createPortal(
    <div className="fixed inset-0 z-[70]" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      {pos && (
        <div
          ref={panel}
          role="menu"
          style={pos}
          className="fade-in fixed overflow-y-auto overscroll-contain rounded-xl border border-line bg-surface py-1 text-sm shadow-[0_16px_48px_-12px_rgba(0,0,0,0.5)]"
        >
          {children}
        </div>
      )}
    </div>,
    document.body,
  )
}

/** Пункт меню: иконка, текст с подсказкой, галочка у выбранного. Строки на телефоне выше — под палец. */
export function MenuItem({
  icon, label, hint, selected, onClick, danger, disabled, right,
}: {
  icon?: ReactNode
  label: ReactNode
  hint?: ReactNode
  selected?: boolean
  onClick: () => void
  danger?: boolean
  disabled?: boolean
  right?: ReactNode
}) {
  return (
    <button
      role="menuitem"
      onClick={onClick}
      aria-checked={selected}
      className={`flex w-full items-center gap-2.5 px-4 py-3 text-left hover:bg-surface2 md:mx-1 md:w-[calc(100%-0.5rem)] md:rounded-md md:px-2.5 md:py-[7px] ${danger ? 'text-bad' : ''} ${disabled ? 'opacity-50' : ''}`}
    >
      {icon && <span className="flex shrink-0 items-center">{icon}</span>}
      <span className="min-w-0 flex-1">
        <span className="block truncate text-[15px] md:text-sm">{label}</span>
        {hint && <span className="block truncate text-[12px] leading-snug text-faint md:text-[11px]">{hint}</span>}
      </span>
      {right}
      {selected && <Check size={16} className="shrink-0 text-accent" />}
    </button>
  )
}

export function MenuLabel({ children }: { children: ReactNode }) {
  return <div className="px-4 pt-2.5 pb-1 text-[11px] font-medium text-faint md:px-3.5">{children}</div>
}

export const MenuDivider = () => <div className="my-1 border-t border-line/60" />

export type Option = { value: string; label: string; hint?: string; icon?: ReactNode; disabled?: boolean }

/** Замена нативного <select>: та же кнопка-поле, а список — Dropdown (на телефоне шторка). */
export function Select({
  value, options, onChange, className = '', placeholder = 'Выберите…', title,
}: {
  value: string
  options: Option[]
  onChange: (v: string) => void
  className?: string
  placeholder?: string
  title?: string
}) {
  const [open, setOpen] = useState(false)
  const btn = useRef<HTMLButtonElement>(null)
  const current = options.find((o) => o.value === value)
  return (
    <>
      <button
        ref={btn}
        type="button"
        onClick={() => setOpen(!open)}
        aria-haspopup="listbox"
        aria-expanded={open}
        className={`flex items-center gap-2 text-left ${className}`}
      >
        {current?.icon}
        <span className={`min-w-0 flex-1 truncate ${current ? '' : 'text-faint'}`}>{current?.label ?? placeholder}</span>
        <ChevronDown size={14} className={`shrink-0 text-faint transition-transform ${open ? 'rotate-180' : ''}`} />
      </button>
      {open && (
        <Dropdown anchor={btn} onClose={() => setOpen(false)} width="anchor" title={title}>
          {options.map((o) => (
            <MenuItem
              key={o.value}
              icon={o.icon}
              label={o.label}
              hint={o.hint}
              selected={o.value === value}
              disabled={o.disabled}
              onClick={() => {
                if (o.disabled) return
                setOpen(false)
                onChange(o.value)
              }}
            />
          ))}
        </Dropdown>
      )}
    </>
  )
}
