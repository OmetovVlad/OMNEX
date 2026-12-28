import { lazy, Suspense, useEffect, useRef, type CSSProperties } from 'react'
import { closeTool, toggleTool, toggleToolDrawer, useStore, type WorkspaceTool } from '../store'
import { clampSize } from '../lib/layout'
import { resetPanelSize, setPanelSize, useLayout } from '../lib/layout-store'
import { useElementSize } from '../lib/use-element-size'
import { usePcName } from '../lib/pc'
import { inTelegram } from '../lib/telegram'
import { useDrawerSwipe } from '../lib/use-drawer-swipe'
import { useIsMobile, useScrollLock } from './Sheet'
import { BrowserPanel } from './BrowserPanel'
import { FileExplorer } from './FileExplorer'
import { GitPanel } from './GitPanel'
import { Office } from './Office'
import { ResizeHandle } from './ResizeHandle'
import { ServicesPanel } from './ServicesPanel'
import { AgentsPanel } from './Subagents'
import { AddonPanel } from './AddonPanel'
import { ArgusPanel } from './ArgusPanel'
import { addonTool, useAddons } from '../lib/addons'
import { ARGUS_RAIL, TOOLS, useRailTools } from '../lib/rail-tools'
import { useArgusWidget } from '../lib/argus'
import { useAppearance, visibleItems } from '../lib/appearance'
import { resizeEdge, useShellLayout } from '../lib/theme-layout'

const TerminalPanel = lazy(() => import('./TerminalPanel'))


const CONN = {
  online: { dot: 'bg-ok', text: 'на связи' },
  connecting: { dot: 'bg-warn blink', text: 'подключение…' },
  offline: { dot: 'bg-bad', text: 'недоступен' },
} as const

export function WorkspaceTools() {
  const active = useStore((s) => s.activeTool)
  const conn = useStore((s) => s.conn)
  const terminal = useStore((s) => inTelegram ? s.meta?.terminal_telegram : s.meta?.terminal)
  const pc = usePcName()
  const railTools = useRailTools()
  const railPrefs = useAppearance((s) => s.tools)
  const fileRequest = useStore((s) => s.fileRequest)
  const rail = useRef<HTMLElement>(null)
  const mobile = useIsMobile()
  const open = useStore((s) => s.toolDrawer)
  const sidebar = useStore((s) => s.sidebar)
  const offset = useDrawerSwipe(rail, mobile && !sidebar, open, toggleToolDrawer, 'right')
  useScrollLock(mobile && open)
  useEffect(() => {
    if (!open) return
    if (!mobile) { toggleToolDrawer(false); return }
    const escape = (e: KeyboardEvent) => { if (e.key === 'Escape') toggleToolDrawer(false) }
    window.addEventListener('keydown', escape)
    return () => window.removeEventListener('keydown', escape)
  }, [mobile, open])
  const available = useElementSize(rail, { parent: true })
  const sizes = useLayout((s) => s.sizes)
  const sidebarWidth = clampSize(sizes.sidebar, { min: 220, max: Math.min(480, available.width * .35) })
  const maxWidth = Math.max(320, available.width - sidebarWidth - 52 - 320)
  const sizeKey = active?.startsWith('addon:') ? 'addon' : (active as Exclude<typeof active, `addon:${string}`>) || 'browser'
  const panelWidth = clampSize(sizes[sizeKey], { min: 320, max: maxWidth })
  // Раскладка темы: панель и кнопки могут стоять слева, сверху или снизу; сверху и снизу панель меняет высоту.
  const places = useShellLayout()?.places
  const horizontal = places?.panel === 'top' || places?.panel === 'bottom'
  const maxHeight = Math.max(200, available.height - 240)
  const panelHeight = clampSize(sizes.panelHeight, { min: 200, max: maxHeight })
  const argus = useArgusWidget()
  const availableTools = [...(terminal ? TOOLS : TOOLS.filter((t) => t.id !== 'terminal')), ...(argus ? [ARGUS_RAIL] : [])]
  // Аддоны с панелью встают в ту же колонку, что и встроенные инструменты.
  const addons = useAddons((s) => s.list).filter((a) => a.manifest.panel)
  const addon = addons.find((a) => addonTool(a.repo) === active)
  const tool = addon ? { panel: `Панель ${addon.manifest.panel!.title}`, width: `Ширина панели ${addon.manifest.panel!.title}` } : availableTools.find((t) => t.id === active)
  const close = () => {
    closeTool()
    rail.current?.querySelector<HTMLButtonElement>(`[data-tool="${active}"]`)?.focus({ preventScroll: true })
  }

  return <>
    {active && tool && <aside id="workspace-tool-panel" aria-label={tool.panel} data-place={places?.panel}
      style={{ '--tool-panel-width': `${panelWidth}px`, '--tool-panel-height': `${panelHeight}px` } as CSSProperties}
      className={`app-tool-panel app-${addon ? 'addon' : active}-panel`}>
      {horizontal
        ? <ResizeHandle label={tool.width.replace('Ширина', 'Высота')} edge={resizeEdge(places?.panel, 'left')}
          value={panelHeight} min={200} max={maxHeight} onChange={(height) => setPanelSize('panelHeight', height)} onReset={() => resetPanelSize('panelHeight')} />
        : <ResizeHandle label={tool.width} edge={resizeEdge(places?.panel, 'left')}
          value={panelWidth} min={320} max={maxWidth} onChange={(width) => setPanelSize(sizeKey, width)} onReset={() => resetPanelSize(sizeKey)} />}
      {addon ? <AddonPanel key={addon.repo} addon={addon} onClose={close} />
        : active === 'browser' ? <BrowserPanel onClose={close} />
        : active === 'git' ? <GitPanel onClose={close} />
        : active === 'services' ? <ServicesPanel onClose={close} />
        : active === 'terminal' ? <Suspense fallback={<div className="p-3 text-sm text-muted">Загрузка терминала…</div>}><TerminalPanel onClose={close} /></Suspense>
        : active === 'office' ? <Office compact onClose={close} />
        : active === 'agents' ? <AgentsPanel onClose={close} />
        : active === 'argus' ? <ArgusPanel onClose={close} />
        : <FileExplorer openRequest={fileRequest} onClose={close} />}
    </aside>}
    {mobile && (open || offset !== null) && <div className="drawer-backdrop fixed inset-0 z-[39] bg-black/50"
      style={offset === null ? undefined : { opacity: 1 - offset / (rail.current?.offsetWidth || 1) }}
      onClick={() => toggleToolDrawer(false)} />}
    <nav ref={rail} inert={mobile && !open} data-open={open || undefined}
      style={offset === null ? undefined : { translate: `${offset}px 0`, visibility: 'visible', transition: 'none' }} aria-label="Инструменты" className="app-tool-rail" data-place={places?.rail}>
      {visibleItems(railTools, railPrefs).map(({ id, label: name, icon, addon: a }) => {
        // «Рабочий ПК» заодно показывает, на связи ли компьютер, где работают агенты
        const label = id === 'files' ? `${pc} · ${CONN[conn].text}` : name
        return <button key={id} type="button" data-tool={id}
          aria-label={label} aria-pressed={active === id} aria-expanded={active === id} aria-controls={active === id ? 'workspace-tool-panel' : undefined}
          onClick={() => { toggleTool(id as WorkspaceTool); if (mobile) toggleToolDrawer(false) }} className={`workspace-tool ${active === id ? 'is-active' : ''}`}>
          {icon}
          {id === 'files' && <span aria-hidden="true" className={`workspace-tool-dot ${CONN[conn].dot}`} />}
          {a && !a.settings.configured && <span aria-hidden="true" className="workspace-tool-dot bg-warn" />}
          <span className="workspace-tool-label" aria-hidden="true">{label}</span>
        </button>
      })}
    </nav>
  </>
}
