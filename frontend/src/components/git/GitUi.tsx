import { Check, ChevronRight, Loader2 } from '../../lib/icons'
import { createContext, useCallback, useContext, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'

export const spinner = (size = 14) => <Loader2 size={size} className="shrink-0 animate-spin" />

/** Значение, которое переживает перезагрузку (ширины панелей, режимы диффа). */
export function useStored<T>(key: string, initial: T): [T, (value: T | ((prev: T) => T)) => void] {
  const [value, setValue] = useState<T>(() => {
    try {
      const raw = localStorage.getItem(key)
      if (raw === null) return initial
      const parsed = JSON.parse(raw)
      return typeof parsed === typeof initial ? parsed : initial
    } catch { return initial }
  })
  const set = useCallback((next: T | ((prev: T) => T)) => {
    setValue((prev) => {
      const v = typeof next === 'function' ? (next as (p: T) => T)(prev) : next
      try { localStorage.setItem(key, JSON.stringify(v)) } catch { /* без хранилища просто не запомнится */ }
      return v
    })
  }, [key])
  return [value, set]
}

// ---------- контекстное меню ----------

export type MenuEntry =
  | { label: ReactNode; hint?: string; icon?: ReactNode; danger?: boolean; disabled?: boolean; onClick: () => void; children?: undefined }
  | { label: ReactNode; icon?: ReactNode; children: MenuEntry[]; disabled?: boolean }
  | 'divider'
  | { title: string }

type MenuState = { x: number; y: number; items: MenuEntry[] } | null
const MenuContext = createContext<(e: { clientX: number; clientY: number }, items: MenuEntry[]) => void>(() => {})
export const useContextMenu = () => useContext(MenuContext)

export function ContextMenuHost({ children }: { children: ReactNode }) {
  const [menu, setMenu] = useState<MenuState>(null)
  const open = useCallback((e: { clientX: number; clientY: number }, items: MenuEntry[]) => {
    setMenu({ x: e.clientX, y: e.clientY, items: items.filter(Boolean) })
  }, [])
  return <MenuContext.Provider value={open}>
    {children}
    {menu && <MenuPanel x={menu.x} y={menu.y} items={menu.items} onClose={() => setMenu(null)} root />}
  </MenuContext.Provider>
}

function MenuPanel({ x, y, items, onClose, root }: { x: number; y: number; items: MenuEntry[]; onClose: () => void; root?: boolean }) {
  const panel = useRef<HTMLDivElement>(null)
  const [pos, setPos] = useState({ left: x, top: y })
  const [sub, setSub] = useState<{ index: number; x: number; y: number } | null>(null)
  useLayoutEffect(() => {
    const el = panel.current
    if (!el) return
    const r = el.getBoundingClientRect()
    const left = x + r.width > window.innerWidth - 8 ? Math.max(8, (root ? x : x - r.width - 4) - (root ? r.width : 0)) : x
    const top = y + r.height > window.innerHeight - 8 ? Math.max(8, window.innerHeight - r.height - 8) : y
    setPos({ left, top })
    if (root) el.querySelector<HTMLButtonElement>('button:not(:disabled)')?.focus({ preventScroll: true })
  }, [x, y, root])
  useEffect(() => {
    if (!root) return
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); onClose() } }
    window.addEventListener('keydown', onKey, true)
    window.addEventListener('resize', onClose)
    window.addEventListener('blur', onClose)
    return () => { window.removeEventListener('keydown', onKey, true); window.removeEventListener('resize', onClose); window.removeEventListener('blur', onClose) }
  }, [root, onClose])
  const onKeyDown = (e: React.KeyboardEvent) => {
    const buttons = [...(panel.current?.querySelectorAll<HTMLButtonElement>(':scope > button:not(:disabled)') || [])]
    const i = buttons.indexOf(document.activeElement as HTMLButtonElement)
    if (e.key === 'ArrowDown') { e.preventDefault(); buttons[(i + 1) % buttons.length]?.focus() }
    else if (e.key === 'ArrowUp') { e.preventDefault(); buttons[(i - 1 + buttons.length) % buttons.length]?.focus() }
  }
  const content = <div ref={panel} role="menu" onKeyDown={onKeyDown} style={pos} onContextMenu={(e) => e.preventDefault()}
    className="fade-in fixed z-[80] max-h-[80vh] min-w-52 max-w-80 overflow-y-auto rounded-lg border border-line bg-surface py-1 text-[13px] shadow-[0_16px_48px_-12px_rgba(0,0,0,0.55)]">
    {items.map((item, i) => {
      if (item === 'divider') return <div key={i} className="my-1 border-t border-line/60" />
      if ('title' in item) return <div key={i} className="truncate px-3 pt-1.5 pb-1 text-[11px] font-medium text-faint">{item.title}</div>
      if (item.children) return <button key={i} role="menuitem" aria-haspopup="menu" disabled={item.disabled}
        onMouseEnter={(e) => { const r = e.currentTarget.getBoundingClientRect(); setSub({ index: i, x: r.right + 2, y: r.top - 4 }) }}
        onClick={(e) => { const r = e.currentTarget.getBoundingClientRect(); setSub({ index: i, x: r.right + 2, y: r.top - 4 }) }}
        onKeyDown={(e) => { if (e.key === 'ArrowRight') { const r = e.currentTarget.getBoundingClientRect(); setSub({ index: i, x: r.right + 2, y: r.top - 4 }) } }}
        className="mx-1 flex w-[calc(100%-0.5rem)] items-center gap-2 rounded-md px-2 py-[5px] text-left hover:bg-surface2 focus:bg-surface2 focus:outline-none disabled:opacity-40">
        <span className="flex w-4 shrink-0 justify-center text-muted">{item.icon}</span>
        <span className="min-w-0 flex-1 truncate">{item.label}</span>
        <ChevronRight size={13} className="shrink-0 text-faint" />
      </button>
      return <button key={i} role="menuitem" disabled={item.disabled} title={item.hint}
        onMouseEnter={() => setSub(null)}
        onClick={() => { onClose(); item.onClick() }}
        className={`mx-1 flex w-[calc(100%-0.5rem)] items-center gap-2 rounded-md px-2 py-[5px] text-left hover:bg-surface2 focus:bg-surface2 focus:outline-none disabled:opacity-40 ${item.danger ? 'text-bad' : ''}`}>
        <span className={`flex w-4 shrink-0 justify-center ${item.danger ? '' : 'text-muted'}`}>{item.icon}</span>
        <span className="min-w-0 flex-1 truncate">{item.label}</span>
      </button>
    })}
    {sub && (() => {
      const entry = items[sub.index]
      return entry && entry !== 'divider' && !('title' in entry) && entry.children
        ? <MenuPanel x={sub.x} y={sub.y} items={entry.children} onClose={onClose} /> : null
    })()}
  </div>
  if (!root) return content
  return createPortal(<div className="fixed inset-0 z-[79]" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose() }}
    onContextMenu={(e) => { e.preventDefault(); onClose() }}>{content}</div>, document.body)
}

// ---------- диалог с полями ----------

export type Field =
  | { kind: 'text'; key: string; label: string; value?: string; placeholder?: string; mono?: boolean; required?: boolean }
  | { kind: 'textarea'; key: string; label: string; value?: string; placeholder?: string; rows?: number }
  | { kind: 'checkbox'; key: string; label: string; value?: boolean; hint?: string }
  | { kind: 'radio'; key: string; label?: string; value: string; options: { value: string; label: string; hint?: string; danger?: boolean }[] }
  | { kind: 'select'; key: string; label: string; value: string; options: { value: string; label: string }[] }
  | { kind: 'note'; text: ReactNode; tone?: 'warn' | 'bad' | 'muted' }

export type DialogSpec = { title: string; fields: Field[]; submit: string; danger?: boolean; icon?: ReactNode }
export type DialogValues = Record<string, string | boolean>
type Pending = DialogSpec & { resolve: (values: DialogValues | null) => void }

const DialogContext = createContext<(spec: DialogSpec) => Promise<DialogValues | null>>(async () => null)
export const useDialog = () => useContext(DialogContext)

export function DialogHost({ children }: { children: ReactNode }) {
  const [pending, setPending] = useState<Pending | null>(null)
  const ask = useCallback((spec: DialogSpec) => new Promise<DialogValues | null>((resolve) => setPending({ ...spec, resolve })), [])
  return <DialogContext.Provider value={ask}>
    {children}
    {pending && <FormDialog key={pending.title} spec={pending} onDone={(values) => { pending.resolve(values); setPending(null) }} />}
  </DialogContext.Provider>
}

function FormDialog({ spec, onDone }: { spec: DialogSpec; onDone: (values: DialogValues | null) => void }) {
  const [values, setValues] = useState<DialogValues>(() => Object.fromEntries(spec.fields.flatMap((f) =>
    f.kind === 'note' ? [] : [[f.key, f.kind === 'checkbox' ? !!f.value : f.value ?? '']])))
  const form = useRef<HTMLFormElement>(null)
  useEffect(() => {
    form.current?.querySelector<HTMLElement>('input[type=text], textarea, input:checked, input, button[type=submit]')?.focus()
    const select = form.current?.querySelector<HTMLInputElement>('input[type=text]')
    select?.select()
  }, [])
  const missing = spec.fields.some((f) => f.kind === 'text' && f.required && !String(values[f.key] || '').trim())
  const set = (key: string, value: string | boolean) => setValues((v) => ({ ...v, [key]: value }))
  return createPortal(
    <div className="fixed inset-0 z-[75] flex items-start justify-center bg-black/35 p-4 pt-[12vh]" onMouseDown={(e) => { if (e.target === e.currentTarget) onDone(null) }}>
      <form ref={form} role="dialog" aria-modal="true" aria-label={spec.title}
        onKeyDown={(e) => { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); onDone(null) } }}
        onSubmit={(e) => { e.preventDefault(); if (!missing) onDone(values) }}
        className="fade-in w-full max-w-md rounded-xl border border-line bg-surface shadow-[0_24px_70px_-14px_rgba(0,0,0,0.6)]">
        <div className="flex items-center gap-2 border-b border-line px-4 py-3">
          {spec.icon && <span className="text-muted">{spec.icon}</span>}
          <h2 className="min-w-0 flex-1 truncate text-[14px] font-semibold">{spec.title}</h2>
        </div>
        <div className="max-h-[60vh] space-y-3 overflow-y-auto px-4 py-3 text-[13px]">
          {spec.fields.map((f, i) => {
            if (f.kind === 'note') return <p key={i} className={`text-xs leading-relaxed whitespace-pre-wrap ${f.tone === 'bad' ? 'text-bad' : f.tone === 'warn' ? 'text-warn' : 'text-muted'}`}>{f.text}</p>
            if (f.kind === 'text') return <label key={f.key} className="block">
              <span className="mb-1 block text-xs text-muted">{f.label}</span>
              <input type="text" value={String(values[f.key] ?? '')} placeholder={f.placeholder} onChange={(e) => set(f.key, e.target.value)}
                spellCheck={false} className={`h-8 w-full rounded-md border border-line bg-bg px-2.5 outline-none focus:border-accent/60 ${f.mono ? 'font-mono text-[12.5px]' : ''}`} />
            </label>
            if (f.kind === 'textarea') return <label key={f.key} className="block">
              <span className="mb-1 block text-xs text-muted">{f.label}</span>
              <textarea value={String(values[f.key] ?? '')} placeholder={f.placeholder} rows={f.rows ?? 3} onChange={(e) => set(f.key, e.target.value)}
                className="w-full resize-y rounded-md border border-line bg-bg px-2.5 py-1.5 outline-none focus:border-accent/60" />
            </label>
            if (f.kind === 'checkbox') return <label key={f.key} className="flex cursor-pointer items-start gap-2">
              <input type="checkbox" checked={!!values[f.key]} onChange={(e) => set(f.key, e.target.checked)} className="mt-0.5 accent-[var(--color-accent)]" />
              <span><span className="block">{f.label}</span>{f.hint && <span className="block text-[11px] text-faint">{f.hint}</span>}</span>
            </label>
            if (f.kind === 'select') return <label key={f.key} className="block">
              <span className="mb-1 block text-xs text-muted">{f.label}</span>
              <select value={String(values[f.key])} onChange={(e) => set(f.key, e.target.value)} className="h-8 w-full rounded-md border border-line bg-bg px-2 outline-none focus:border-accent/60">
                {f.options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
              </select>
            </label>
            return <fieldset key={f.key} className="space-y-1.5">
              {f.label && <legend className="mb-1 text-xs text-muted">{f.label}</legend>}
              {f.options.map((o) => <label key={o.value} className={`flex cursor-pointer items-start gap-2 rounded-md border px-2.5 py-2 ${values[f.key] === o.value ? 'border-accent/50 bg-accent/5' : 'border-line'}`}>
                <input type="radio" name={f.key} checked={values[f.key] === o.value} onChange={() => set(f.key, o.value)} className="mt-0.5 accent-[var(--color-accent)]" />
                <span className="min-w-0"><span className={`block ${o.danger ? 'text-bad' : ''}`}>{o.label}</span>{o.hint && <span className="block text-[11px] text-faint">{o.hint}</span>}</span>
              </label>)}
            </fieldset>
          })}
        </div>
        <div className="flex justify-end gap-2 border-t border-line px-4 py-3">
          <button type="button" onClick={() => onDone(null)} className="rounded-md border border-line px-3 py-1.5 text-[13px] hover:bg-surface2">Отмена</button>
          <button type="submit" disabled={missing} className={`rounded-md px-3 py-1.5 text-[13px] font-medium disabled:opacity-40 ${spec.danger ? 'bg-bad text-white hover:brightness-110' : 'bg-accent text-on-accent hover:brightness-110'}`}>{spec.submit}</button>
        </div>
      </form>
    </div>,
    document.body,
  )
}

/** Подтверждение одной кнопкой — короткая форма диалога. */
export function useConfirm() {
  const ask = useDialog()
  return useCallback(async (title: string, text: ReactNode, submit: string, danger = false) =>
    !!(await ask({ title, submit, danger, fields: [{ kind: 'note', text }] })), [ask])
}

// ---------- разделитель панелей ----------

export function Splitter({ value, onChange, min, max, vertical = false, invert = false }: {
  value: number; onChange: (v: number) => void; min: number; max: number; vertical?: boolean; invert?: boolean
}) {
  const drag = useRef<{ start: number; value: number } | null>(null)
  const [active, setActive] = useState(false)
  return <div role="separator" aria-orientation={vertical ? 'horizontal' : 'vertical'} aria-valuenow={Math.round(value)} tabIndex={-1}
    onPointerDown={(e) => { if (e.button !== 0) return; e.preventDefault(); e.currentTarget.setPointerCapture(e.pointerId); drag.current = { start: vertical ? e.clientY : e.clientX, value }; setActive(true) }}
    onPointerMove={(e) => {
      const d = drag.current
      if (!d) return
      const delta = (vertical ? e.clientY : e.clientX) - d.start
      onChange(Math.max(min, Math.min(max, d.value + (invert ? -delta : delta))))
    }}
    onPointerUp={() => { drag.current = null; setActive(false) }} onPointerCancel={() => { drag.current = null; setActive(false) }}
    className={`git-splitter relative z-[2] shrink-0 ${vertical ? 'h-px w-full cursor-row-resize' : 'h-full w-px cursor-col-resize'} ${active ? 'is-active' : ''}`} />
}

export function Check16({ on }: { on: boolean }) {
  return on ? <Check size={14} className="text-accent" /> : <span className="inline-block w-3.5" />
}
