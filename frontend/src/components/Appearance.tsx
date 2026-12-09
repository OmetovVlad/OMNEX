import { ArrowDown, ArrowUp, Check, Eye, EyeOff, GripVertical, Monitor, Moon, Palette, Store, Sun } from '../lib/icons'
import { useState, useSyncExternalStore, type ReactNode } from 'react'
import { arrange, DEFAULT_RECENT_CHATS, moveItem, NAV_ITEMS, PERCENT, resetList, setRecentChats, setResizer, setWidthMode, setWidthPercent, toggleHidden, useAppearance, type ListKey, type WidthMode } from '../lib/appearance'
import { PANEL_SPECS } from '../lib/layout'
import { resetPanelSize, setPanelSize, useLayout } from '../lib/layout-store'
import { BASE_PALETTES, supportsMode, useMarketplace, type ThemeManifest } from '../lib/marketplace'
import { useRailTools } from '../lib/rail-tools'
import { getMode, getThemeId, setMode, setThemeId, subscribeTheme, systemTheme, themePreference, wantedTheme, type ThemeMode } from '../lib/theme'
import { closeWindow, openWindow } from '../lib/windows'
import { ManifestMini, ThemeMini } from './ThemeMini'
import { Window, WindowBody } from './Window'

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

function ThemeCard({ active, label, hint, title = label, preview, onSelect }: { active: boolean; label: string; hint?: string; title?: string; preview: ReactNode; onSelect: () => void }) {
  return (
    <button type="button" role="radio" aria-checked={active} onClick={onSelect} title={title}
      className={`group min-w-0 rounded-xl border p-1.5 text-left transition-colors ${active ? 'border-accent ring-1 ring-accent' : 'border-line hover:border-faint/70'}`}>
      <span className="relative block aspect-[16/10] overflow-hidden rounded-lg border border-line/60">
        {preview}
        {active && <span className="absolute top-1 right-1 flex size-4 items-center justify-center rounded-full bg-accent text-on-accent"><Check size={11} strokeWidth={3} /></span>}
      </span>
      <span className="mt-1.5 block truncate px-0.5 text-[13px]">{label}</span>
      {hint && <span className="block truncate px-0.5 text-[11px] text-faint">{hint}</span>}
    </button>
  )
}

const MODES: [ThemeMode, string, typeof Sun][] = [['system', 'Системная', Monitor], ['light', 'Светлая', Sun], ['dark', 'Тёмная', Moon]]

/** Строка состояния для useSyncExternalStore: тема, режим и (для «Системной») текущая тема системы. */
const themeState = () => `${getThemeId()}|${getMode()}|${systemTheme()}`

/** Только один режим у темы: подпись под карточкой. */
function onlyMode(manifest: ThemeManifest) {
  const other = manifest.base === 'light' ? 'dark' : 'light'
  if (supportsMode(manifest, other)) return undefined
  return manifest.base === 'light' ? 'только светлая' : 'только тёмная'
}

function ThemePicker() {
  useSyncExternalStore(subscribeTheme, themeState)
  const id = getThemeId()
  const mode = getMode()
  const wanted = wantedTheme(mode)
  const themes = useMarketplace((s) => s.installed).filter((p): p is typeof p & { manifest: ThemeManifest } => p.manifest.type === 'theme')
  const current = themes.find(({ repo }) => themePreference(repo) === id)?.manifest
  return (
    <Section title="Тема" action={
      <button type="button" onClick={() => openWindow('marketplace')} className="flex items-center gap-1 rounded-md px-1.5 py-0.5 text-xs text-muted hover:bg-surface2 hover:text-fg">
        <Store size={12} /> Ещё темы
      </button>
    }>
      <div role="radiogroup" aria-label="Тема" className="grid grid-cols-3 gap-2 sm:grid-cols-4">
        <ThemeCard active={id === 'omnex'} label="OMNEX" title="Стандартная тема OMNEX" onSelect={() => setThemeId('omnex')}
          preview={<ThemeMini palette={BASE_PALETTES[wanted]} />} />
        {themes.map(({ repo, manifest }) => (
          <ThemeCard key={repo} active={themePreference(repo) === id} label={manifest.name} hint={onlyMode(manifest)}
            onSelect={() => setThemeId(themePreference(repo))} preview={<ManifestMini manifest={manifest} mode={wanted} />} />
        ))}
      </div>
      <div role="radiogroup" aria-label="Режим" className="flex gap-0.5 rounded-[calc(10px*var(--radius-scale,1))] border border-line/70 bg-bg p-[3px]">
        {MODES.map(([value, label, Icon]) => (
          <button key={value} type="button" role="radio" aria-checked={mode === value} onClick={() => setMode(value)}
            title={value === 'system' ? 'Светлая или тёмная вслед за устройством' : undefined}
            className={`flex h-8 min-w-0 flex-1 items-center justify-center gap-1.5 rounded-[calc(7px*var(--radius-scale,1))] px-1 text-xs transition-colors sm:px-2 sm:text-[13px] ${mode === value ? 'bg-surface2 text-fg ring-1 ring-line' : 'text-muted hover:text-fg'}`}>
            <Icon size={14} className="shrink-0" /><span className="truncate">{label}</span>
          </button>
        ))}
      </div>
      {current && !supportsMode(current, wanted) && <p className="px-1 text-xs text-faint">
        У темы «{current.name}» нет {wanted === 'light' ? 'светлого' : 'тёмного'} варианта — она остаётся {current.base === 'light' ? 'светлой' : 'тёмной'}.
      </p>}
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

/** Окно «Оформление». Настройки общие для всех устройств (lib/synced.ts). */
export function Appearance() {
  const tools = useRailTools()
  const recentChats = useAppearance((s) => s.recentChats)
  const nav = NAV_ITEMS.map(({ id, label, icon: Icon }) => ({ id, label, icon: <Icon size={16} /> }))
  return (
    <Window id="appearance" title="Оформление" icon={<Palette size={16} />} onClose={() => closeWindow('appearance')} mobile="sheet" size={{ w: 560, h: 700 }} min={{ w: 380, h: 320 }}>
      <WindowBody className="space-y-6 pt-4">
        <ThemePicker />
        <WidthSettings />
        <Section title="Список чатов" action={recentChats !== DEFAULT_RECENT_CHATS ? resetButton(() => setRecentChats(DEFAULT_RECENT_CHATS)) : undefined}>
          <label className="flex items-center justify-between gap-3 px-1 text-[13px]">
            Последних чатов в проекте
            <input key={recentChats} type="number" min={1} step={1} inputMode="numeric" defaultValue={recentChats}
              onBlur={(e) => { e.currentTarget.value = String(setRecentChats(e.currentTarget.valueAsNumber)) }}
              onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur() }}
              className="w-20 rounded-lg border border-line bg-bg px-2 py-1.5 text-fg" />
          </label>
        </Section>
        <OrderList listKey="nav" title="Боковое меню" hint="пункты над списком проектов" items={nav} />
        <OrderList listKey="tools" title="Панель инструментов" hint="кнопки справа" items={tools} />
      </WindowBody>
    </Window>
  )
}
