import { ArrowDown, ArrowUp, Check, Eye, EyeOff, GripVertical, Monitor, Moon, Palette, Store, Sun } from '../lib/icons'
import { useState, useSyncExternalStore, type ReactNode } from 'react'
import { arrange, moveItem, NAV_ITEMS, PERCENT, resetList, setResizer, setWidthMode, setWidthPercent, toggleHidden, useAppearance, type ListKey, type WidthMode } from '../lib/appearance'
import { PANEL_SPECS } from '../lib/layout'
import { resetPanelSize, setPanelSize, useLayout } from '../lib/layout-store'
import { themeColors, useMarketplace, type ThemeManifest } from '../lib/marketplace'
import { useRailTools } from '../lib/rail-tools'
import { getPref, setPref, subscribeTheme, themePreference, type ThemePref } from '../lib/theme'
import { closeWindow, openWindow } from '../lib/windows'
import { Window, WindowBody } from './Window'

const LIGHT = { bg: '#fafafa', side: '#f3f3f4', surface2: '#e9e9ec', fg: '#18181b', accent: '#d97757' }
const DARK = { bg: '#0e0f11', side: '#0a0b0d', surface2: '#1f2126', fg: '#e6e9ef', accent: '#d97757' }
type Swatch = typeof LIGHT

function Section({ title, hint, action, children }: { title: string; hint?: string; action?: ReactNode; children: ReactNode }) {
  return (
    <section className="space-y-2.5">
      <div className="flex items-baseline gap-2">
        <h3 className="text-sm font-semibold">{title}</h3>
        {hint && <span className="min-w-0 flex-1 truncate text-xs text-faint">{hint}</span>}
        {action && <span className="ml-auto shrink-0">{action}</span>}
      </div>
      {children}
    </section>
  )
}

const resetButton = (onClick: () => void) => (
  <button type="button" onClick={onClick} className="rounded-md px-1.5 py-0.5 text-xs text-muted hover:bg-surface2 hover:text-fg">Сбросить</button>
)

/** Миниатюра темы: боковая панель, сообщение и акцентная кнопка. */
function Mini({ c }: { c: Swatch }) {
  return (
    <span className="flex h-full w-full" style={{ background: c.bg }}>
      <span className="h-full w-[28%]" style={{ background: c.side }} />
      <span className="flex flex-1 flex-col justify-end gap-1 p-1.5">
        <span className="ml-auto h-1.5 w-3/5 rounded-full" style={{ background: c.surface2 }} />
        <span className="h-1.5 w-4/5 rounded-full opacity-60" style={{ background: c.fg }} />
        <span className="h-2 w-5 rounded-full" style={{ background: c.accent }} />
      </span>
    </span>
  )
}

function ThemeCard({ pref, current, label, title = label, icon, preview }: { pref: ThemePref; current: ThemePref; label: string; title?: string; icon?: ReactNode; preview: ReactNode }) {
  const active = pref === current
  return (
    <button type="button" role="radio" aria-checked={active} onClick={() => setPref(pref)} title={title}
      className={`group min-w-0 rounded-xl border p-1.5 text-left transition-colors ${active ? 'border-accent ring-1 ring-accent' : 'border-line hover:border-faint/70'}`}>
      <span className="relative block aspect-[16/10] overflow-hidden rounded-lg border border-line/60">
        {preview}
        {active && <span className="absolute top-1 right-1 flex size-4 items-center justify-center rounded-full bg-accent text-on-accent"><Check size={11} strokeWidth={3} /></span>}
      </span>
      <span className="mt-1.5 flex items-center gap-1.5 px-0.5 text-[13px]">
        {icon && <span className="shrink-0 text-muted">{icon}</span>}
        <span className="truncate">{label}</span>
      </span>
    </button>
  )
}

function ThemePicker() {
  const pref = useSyncExternalStore(subscribeTheme, getPref)
  const themes = useMarketplace((s) => s.installed).filter((p): p is typeof p & { manifest: ThemeManifest } => p.manifest.type === 'theme')
  return (
    <Section title="Тема" action={
      <button type="button" onClick={() => openWindow('marketplace')} className="flex items-center gap-1 rounded-md px-1.5 py-0.5 text-xs text-muted hover:bg-surface2 hover:text-fg">
        <Store size={12} /> Ещё темы
      </button>
    }>
      <div role="radiogroup" aria-label="Тема" className="grid grid-cols-3 gap-2 sm:grid-cols-4">
        <ThemeCard pref="system" current={pref} label="Системная" title="Как в системе: светлая или тёмная вслед за устройством" icon={<Monitor size={13} />}
          preview={<span className="relative block h-full w-full"><Mini c={LIGHT} /><span className="absolute inset-0 [clip-path:polygon(100%_0,100%_100%,0_100%)]"><Mini c={DARK} /></span></span>} />
        <ThemeCard pref="light" current={pref} label="Светлая" icon={<Sun size={13} />} preview={<Mini c={LIGHT} />} />
        <ThemeCard pref="dark" current={pref} label="Тёмная" icon={<Moon size={13} />} preview={<Mini c={DARK} />} />
        {themes.map(({ repo, manifest }) => {
          const c = themeColors(manifest)
          return <ThemeCard key={repo} pref={themePreference(repo)} current={pref} label={manifest.name}
            preview={<Mini c={{ bg: c.bg, side: c.side, surface2: c.surface2, fg: c.fg, accent: c.accent }} />} />
        })}
      </div>
    </Section>
  )
}

const WIDTH_MODES: [WidthMode, string][] = [['fixed', 'Фиксированная'], ['percent', 'В процентах'], ['full', 'Во всю ширину']]

function Toggle({ checked, disabled, label, hint, onChange }: { checked: boolean; disabled?: boolean; label: string; hint?: string; onChange: (value: boolean) => void }) {
  return (
    <button type="button" role="switch" aria-checked={checked} disabled={disabled} onClick={() => onChange(!checked)}
      className="flex w-full items-center gap-3 rounded-xl px-1 py-1.5 text-left disabled:opacity-50">
      <span className="min-w-0 flex-1">
        <span className="block text-[13px]">{label}</span>
        {hint && <span className="block text-xs text-faint">{hint}</span>}
      </span>
      <span className={`relative h-5 w-9 shrink-0 rounded-full transition-colors ${checked ? 'bg-accent' : 'bg-line'}`}>
        <span className={`absolute top-0.5 h-4 w-4 rounded-full bg-white shadow transition-all ${checked ? 'left-[18px]' : 'left-0.5'}`} />
      </span>
    </button>
  )
}

function Slider({ label, value, min, max, step, unit, onChange, onReset }: { label: string; value: number; min: number; max: number; step: number; unit: string; onChange: (value: number) => void; onReset: () => void }) {
  return (
    <div className="flex items-center gap-3">
      <input type="range" aria-label={label} min={min} max={max} step={step} value={value} onChange={(e) => onChange(Number(e.target.value))}
        className="min-w-0 flex-1 accent-[var(--color-accent)]" />
      <span className="w-16 shrink-0 text-right text-[13px] tabular-nums">{value} {unit}</span>
      {resetButton(onReset)}
    </div>
  )
}

function WidthSettings() {
  const mode = useAppearance((s) => s.width)
  const percent = useAppearance((s) => s.percent)
  const resizer = useAppearance((s) => s.resizer)
  const px = useLayout((s) => s.sizes.content)
  const spec = PANEL_SPECS.content
  return (
    <Section title="Ширина контента" hint="чат, задания, скиллы">
      <div role="radiogroup" aria-label="Ширина контента" className="flex gap-0.5 rounded-[calc(10px*var(--radius-scale,1))] border border-line/70 bg-bg p-[3px]">
        {WIDTH_MODES.map(([value, label]) => (
          <button key={value} type="button" role="radio" aria-checked={mode === value} onClick={() => setWidthMode(value)}
            className={`h-8 min-w-0 flex-1 truncate rounded-[calc(7px*var(--radius-scale,1))] px-1 text-xs transition-colors sm:px-2 sm:text-[13px] ${mode === value ? 'bg-surface2 text-fg ring-1 ring-line' : 'text-muted hover:text-fg'}`}>
            {label}
          </button>
        ))}
      </div>
      {mode === 'fixed' && <Slider label="Ширина в пикселях" value={px} min={spec.min} max={spec.max} step={8} unit="px"
        onChange={(v) => setPanelSize('content', v)} onReset={() => resetPanelSize('content')} />}
      {mode === 'percent' && <Slider label="Ширина в процентах" value={percent} min={PERCENT.min} max={PERCENT.max} step={1} unit="%"
        onChange={setWidthPercent} onReset={() => setWidthPercent(PERCENT.default)} />}
      {mode === 'full' && <p className="px-1 text-xs text-faint">Текст и поле ввода занимают всю область между боковыми панелями.</p>}
      <Toggle checked={resizer && mode !== 'full'} disabled={mode === 'full'} onChange={setResizer}
        label="Ручка ширины в чате" hint="Разделитель у края контента: потяните, чтобы изменить ширину" />
    </Section>
  )
}

type Row = { id: string; label: string; icon: ReactNode }

/** Список кнопок: показать или скрыть, переставить стрелками или перетаскиванием. */
function OrderList({ listKey, title, hint, items }: { listKey: ListKey; title: string; hint: string; items: Row[] }) {
  const prefs = useAppearance((s) => s[listKey])
  const rows = arrange(items, prefs)
  const ids = rows.map((r) => r.id)
  const hidden = new Set(prefs.hidden)
  const [dragging, setDragging] = useState<string | null>(null)
  const changed = prefs.order.length > 0 || prefs.hidden.length > 0
  return (
    <Section title={title} hint={hint} action={changed ? resetButton(() => resetList(listKey)) : undefined}>
      <ul className="divide-y divide-line overflow-hidden rounded-xl border border-line bg-bg/50">
        {rows.map((row, index) => {
          const off = hidden.has(row.id)
          return (
            <li key={row.id} draggable
              onDragStart={(e) => { setDragging(row.id); e.dataTransfer.effectAllowed = 'move' }}
              onDragEnd={() => setDragging(null)}
              onDragOver={(e) => {
                if (!dragging || dragging === row.id) return
                e.preventDefault()
                moveItem(listKey, ids, dragging, index - ids.indexOf(dragging))
              }}
              onDrop={(e) => e.preventDefault()}
              className={`flex items-center gap-2 py-1 pr-1.5 pl-1 ${dragging === row.id ? 'bg-surface2' : ''}`}>
              <GripVertical size={14} className="shrink-0 cursor-grab text-faint max-md:hidden" aria-hidden="true" />
              <span className={`flex size-7 shrink-0 items-center justify-center [&_svg]:size-4 ${off ? 'text-faint' : 'text-muted'}`}>{row.icon}</span>
              <span className={`min-w-0 flex-1 truncate text-[13px] ${off ? 'text-faint line-through decoration-faint/60' : ''}`}>{row.label}</span>
              <button type="button" onClick={() => moveItem(listKey, ids, row.id, -1)} disabled={index === 0}
                aria-label={`Выше: ${row.label}`} title="Выше" className="flex size-7 items-center justify-center rounded-md text-muted hover:bg-surface2 hover:text-fg disabled:opacity-30">
                <ArrowUp size={14} />
              </button>
              <button type="button" onClick={() => moveItem(listKey, ids, row.id, 1)} disabled={index === rows.length - 1}
                aria-label={`Ниже: ${row.label}`} title="Ниже" className="flex size-7 items-center justify-center rounded-md text-muted hover:bg-surface2 hover:text-fg disabled:opacity-30">
                <ArrowDown size={14} />
              </button>
              <button type="button" onClick={() => toggleHidden(listKey, row.id)} aria-pressed={!off}
                aria-label={`${off ? 'Показать' : 'Скрыть'}: ${row.label}`} title={off ? 'Показать' : 'Скрыть'}
                className={`flex size-7 items-center justify-center rounded-md hover:bg-surface2 ${off ? 'text-faint hover:text-fg' : 'text-muted hover:text-fg'}`}>
                {off ? <EyeOff size={14} /> : <Eye size={14} />}
              </button>
            </li>
          )
        })}
      </ul>
    </Section>
  )
}

/** Окно «Оформление»: тема, ширина контента и кнопки боковых панелей. Всё хранится в этом браузере. */
export function Appearance() {
  const tools = useRailTools()
  const nav = NAV_ITEMS.map(({ id, label, icon: Icon }) => ({ id, label, icon: <Icon size={16} /> }))
  return (
    <Window id="appearance" title="Оформление" icon={<Palette size={16} />} onClose={() => closeWindow('appearance')} mobile="sheet" size={{ w: 560, h: 700 }} min={{ w: 380, h: 320 }}>
      <WindowBody className="space-y-6 pt-4">
        <ThemePicker />
        <WidthSettings />
        <OrderList listKey="nav" title="Боковое меню" hint="пункты над списком проектов" items={nav} />
        <OrderList listKey="tools" title="Панель инструментов" hint="кнопки справа" items={tools} />
      </WindowBody>
    </Window>
  )
}
