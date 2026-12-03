import { Building2, GitBranch, Globe, ListTree, Monitor, Server, Terminal } from 'lucide-react'
import { lazy, Suspense, useRef, type CSSProperties } from 'react'
import { closeTool, toggleTool, useStore } from '../store'
import { clampSize } from '../lib/layout'
import { resetPanelSize, setPanelSize, useLayout } from '../lib/layout-store'
import { useElementSize } from '../lib/use-element-size'
import { usePcName } from '../lib/pc'
import { inTelegram } from '../lib/telegram'
import { BrowserPanel } from './BrowserPanel'
import { FileExplorer } from './FileExplorer'
import { GitPanel } from './GitPanel'
import { Office } from './Office'
import { ResizeHandle } from './ResizeHandle'
import { ServicesPanel } from './ServicesPanel'
import { AgentsPanel } from './Subagents'
import { AddonIcon } from './AddonIcon'
import { AddonPanel } from './AddonPanel'
import { addonTool, useAddons } from '../lib/addons'

const TerminalPanel = lazy(() => import('./TerminalPanel'))

const tools = [
  { id: 'browser', label: 'Браузер', icon: Globe, panel: 'Панель браузера', width: 'Ширина панели браузера' },
  { id: 'files', label: 'Рабочий ПК', icon: Monitor, panel: 'Панель файлов', width: 'Ширина панели файлов' },
  { id: 'git', label: 'Git', icon: GitBranch, panel: 'Панель git', width: 'Ширина панели git' },
  { id: 'services', label: 'Службы', icon: Server, panel: 'Панель служб', width: 'Ширина панели служб' },
  { id: 'terminal', label: 'Терминал', icon: Terminal, panel: 'Терминал сервера', width: 'Ширина терминала' },
  { id: 'agents', label: 'Задачи сессии', icon: ListTree, panel: 'Панель задач сессии', width: 'Ширина панели задач' },
  { id: 'office', label: 'Офис агентов', icon: Building2, panel: 'Панель офиса агентов', width: 'Ширина панели офиса' },
] as const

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
  const fileRequest = useStore((s) => s.fileRequest)
  const rail = useRef<HTMLElement>(null)
  const available = useElementSize(rail, { parent: true })
  const sizes = useLayout((s) => s.sizes)
  const sidebarWidth = clampSize(sizes.sidebar, { min: 220, max: Math.min(480, available.width * .35) })
  const maxWidth = Math.max(320, available.width - sidebarWidth - 52 - 320)
  const sizeKey = active?.startsWith('addon:') ? 'addon' : (active as Exclude<typeof active, `addon:${string}`>) || 'browser'
  const panelWidth = clampSize(sizes[sizeKey], { min: 320, max: maxWidth })
  const availableTools = terminal ? tools : tools.filter((t) => t.id !== 'terminal')
  // Аддоны с панелью встают в ту же колонку, что и встроенные инструменты.
  const addons = useAddons((s) => s.list).filter((a) => a.manifest.panel)
  const addon = addons.find((a) => addonTool(a.repo) === active)
  const tool = addon ? { panel: `Панель ${addon.manifest.panel!.title}`, width: `Ширина панели ${addon.manifest.panel!.title}` } : availableTools.find((t) => t.id === active)
  const close = () => {
    closeTool()
    rail.current?.querySelector<HTMLButtonElement>(`[data-tool="${active}"]`)?.focus({ preventScroll: true })
  }

  return <>
    {active && tool && <aside id="workspace-tool-panel" aria-label={tool.panel}
      style={{ '--tool-panel-width': `${panelWidth}px` } as CSSProperties}
      className={`app-tool-panel app-${addon ? 'addon' : active}-panel`}>
      <ResizeHandle label={tool.width} edge="left"
        value={panelWidth} min={320} max={maxWidth} onChange={(width) => setPanelSize(sizeKey, width)} onReset={() => resetPanelSize(sizeKey)} />
      {addon ? <AddonPanel key={addon.repo} addon={addon} onClose={close} />
        : active === 'browser' ? <BrowserPanel onClose={close} />
        : active === 'git' ? <GitPanel onClose={close} />
        : active === 'services' ? <ServicesPanel onClose={close} />
        : active === 'terminal' ? <Suspense fallback={<div className="p-3 text-sm text-muted">Загрузка терминала…</div>}><TerminalPanel onClose={close} /></Suspense>
        : active === 'office' ? <Office compact onClose={close} />
        : active === 'agents' ? <AgentsPanel onClose={close} />
        : <FileExplorer openRequest={fileRequest} onClose={close} />}
    </aside>}
    <nav ref={rail} aria-label="Инструменты" className="app-tool-rail">
      {availableTools.map(({ id, label: name, icon: Icon }) => {
        // «Рабочий ПК» заодно показывает, на связи ли компьютер, где работают агенты
        const label = id === 'files' ? `${pc} · ${CONN[conn].text}` : name
        return <button key={id} type="button" data-tool={id}
        aria-label={label} aria-pressed={active === id} aria-expanded={active === id} aria-controls={active === id ? 'workspace-tool-panel' : undefined}
        onClick={() => toggleTool(id)} className={`workspace-tool ${active === id ? 'is-active' : ''}`}>
        <Icon size={19} strokeWidth={1.7} />
        {id === 'files' && <span aria-hidden="true" className={`workspace-tool-dot ${CONN[conn].dot}`} />}
        <span className="workspace-tool-label" aria-hidden="true">{label}</span>
      </button>
      })}
      {addons.map((a) => {
        const id = addonTool(a.repo)
        return <button key={id} type="button" data-tool={id}
          aria-label={a.manifest.panel!.title} aria-pressed={active === id} aria-expanded={active === id} aria-controls={active === id ? 'workspace-tool-panel' : undefined}
          onClick={() => toggleTool(id)} className={`workspace-tool ${active === id ? 'is-active' : ''}`}>
          <AddonIcon addon={a} />
          {!a.settings.configured && <span aria-hidden="true" className="workspace-tool-dot bg-warn" />}
          <span className="workspace-tool-label" aria-hidden="true">{a.manifest.panel!.title}</span>
        </button>
      })}
    </nav>
  </>
}
