import { Menu, Plus } from './lib/icons'
import { lazy, Suspense, useEffect, useLayoutEffect, useMemo, useRef, type CSSProperties } from 'react'
import { ProjectAvatar } from './components/ProjectAvatar'
import { Chat } from './components/Chat'
import { WorkspaceTools } from './components/WorkspaceTools'
import { Jobs } from './components/Jobs'
import { Office } from './components/Office'
import { Skills } from './components/Skills'
import { Accounts } from './components/Accounts'
import { Providers } from './components/Providers'
import { ChatWindows } from './components/ChatWindows'
import { Lightbox } from './components/Lightbox'
import { Login } from './components/Login'
import { Marketplace } from './components/Marketplace'
import { AddonSettings } from './components/AddonSettings'
import { Appearance } from './components/Appearance'
import { ChatStorage } from './components/ChatStorage'
import { ProjectDialog } from './components/ProjectDialog'
import { contentWidthCss, PERCENT, setWidthPercent, useAppearance } from './lib/appearance'
import { loadAddons } from './lib/addons'
import { loadArgus } from './lib/argus'
import { Sidebar } from './components/Sidebar'
import { UpdateDialog, UpdateToast } from './components/UpdateDialog'
import { baseName, foldPath, timeAgo } from './lib/format'
import { listedSessions, primaryFolder, sessionFolder, visibleSessions } from './lib/sessions'
import { initTelegram, setBackButton } from './lib/telegram'
import { applyTheme, watchSystemTheme } from './lib/theme'
import { closeWindow, useWindows } from './lib/windows'
import { checkAuth, closeLightbox, closeProjectDialog, closeToast, closeTool, newSession, toast, toggleAccounts, toggleProviders, toggleSidebar, toggleToolDrawer, useStore } from './store'
import { ResizeHandle } from './components/ResizeHandle'
import { resetPanelSize, setPanelSize, useLayout } from './lib/layout-store'
import { useElementSize } from './lib/use-element-size'
import { useShellLayout } from './lib/theme-layout'

// Git-клиент большой (граф, дифф, подсветка) — грузится только при открытии окна.
const GitClient = lazy(() => import('./components/git/GitClient'))
// Сценарии (список, прогон, редактор) — тоже отдельным чанком.
const Scenarios = lazy(() => import('./components/scenarios/Scenarios'))

function Welcome({ onNew }: { onNew: () => void }) {
  const sessions = useStore((s) => s.sessions)
  const hiddenProjects = useStore((s) => s.hiddenProjects)
  const projects = useStore((s) => s.projects)
  const engine = useStore((s) => s.engine)
  const chatFilter = useStore((s) => s.chatFilter)
  const account = useStore((s) => s.defaultAccount[engine])
  const recent = useMemo(() => {
    const visible = visibleSessions(listedSessions(sessions, hiddenProjects), chatFilter, engine, account)
    const out: { key: string; label: string; folder: string | null; projectId: string | null; updated: number }[] = []
    // сначала проекты с их недавними чатами
    for (const project of projects.filter((item) => !item.hidden)) {
      const items = visible.filter((s) => s.projectId === project.id)
      const updated = Math.max(project.updatedAt || 0, items[0]?.updated || 0)
      out.push({ key: project.id, label: project.name, folder: primaryFolder(project), projectId: project.id, updated })
    }
    // затем папки чатов вне проекта
    for (const s of visible) {
      const cwd = sessionFolder(s)
      if (!cwd || s.projectId) continue
      if (!out.some((x) => x.folder && foldPath(x.folder) === foldPath(cwd))) {
        out.push({ key: `folder:${cwd}`, label: baseName(cwd), folder: cwd, projectId: null, updated: s.updated })
      }
    }
    return out.sort((a, b) => b.updated - a.updated).slice(0, 6)
  }, [sessions, hiddenProjects, projects, chatFilter, engine, account])
  return (
    <div className="flex h-full flex-1 flex-col">
      <header className="pt-safe flex h-12 shrink-0 items-center px-2 md:hidden">
        <button aria-label="Меню" className="rounded-md p-1.5 text-muted hover:bg-surface2" onClick={() => toggleSidebar(true)}>
          <Menu size={19} />
        </button>
      </header>
      <div className="flex flex-1 flex-col items-center justify-center px-6 pb-16">
        <img src="/logo.png" alt="" width={64} height={64} className="size-16" draggable={false} />
        <h1 className="mt-5 text-center font-brand text-[15px] font-semibold tracking-[0.24em]">OMNEX</h1>
        <p className="hero-title mt-4 text-center">
          All intelligence. <span className="dim whitespace-nowrap">One place.</span>
        </p>
        <p className="mt-5 max-w-md text-center text-[15px] leading-relaxed text-muted text-balance">
          One workspace for every AI. One context across every device.
        </p>
        <div className="mt-8 flex items-center gap-4">
          <button onClick={onNew} className="flex h-11 items-center gap-2 rounded-full bg-accent px-6 text-[15px] font-medium text-on-accent hover:bg-accent-hi">
            <Plus size={17} /> Новая сессия
          </button>
          <span className="meta max-md:hidden" title="Или Ctrl+Shift+O, если браузер его не перехватывает">Alt+N</span>
        </div>
        {recent.length > 0 && (
          <div className="mt-12 w-full max-w-xl">
            <div className="caption mb-2.5 px-0.5">Быстрый старт в проекте</div>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
              {recent.map((r) => (
                <button
                  key={r.key}
                  onClick={() => newSession(r.folder, undefined, [], r.projectId).catch((e) => toast(e.message))}
                  className="flex items-center gap-2.5 rounded-xl border border-line bg-surface px-3 py-2.5 text-left hover:border-faint/60 hover:bg-surface2"
                >
                  <ProjectAvatar name={r.label} size={26} />
                  <span className="min-w-0">
                    <span className="block truncate text-[13px] font-medium">{r.label}</span>
                    <span className="meta block">{timeAgo(r.updated)}</span>
                  </span>
                </button>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  )
}

export default function App() {
  const auth = useStore((s) => s.auth)
  const engine = useStore((s) => s.engine)
  const current = useStore((s) => s.current)
  const page = useStore((s) => s.page)
  const activeTool = useStore((s) => s.activeTool)
  const view = useStore((s) => (s.current ? s.views[s.current] : undefined))
  const toastMessage = useStore((s) => s.toast)
  const startSession = () => { newSession().catch((e) => toast(e.message)) }
  const main = useRef<HTMLElement>(null)
  const mainSize = useElementSize(main, { active: auth === 'in' })
  const contentWidth = useLayout((s) => s.sizes.content)
  const widthMode = useAppearance((s) => s.width)
  const widthPercent = useAppearance((s) => s.percent)
  const showResizer = useAppearance((s) => s.resizer)
  const shell = useShellLayout()
  // Стартовый экран не зависит от ширины области — разделитель там двигался бы вхолостую.
  const welcome = !['jobs', 'office', 'skills', 'agents', 'scenarios'].includes(page) && !(current && view)

  const sidebar = useStore((s) => s.sidebar)
  const toolDrawer = useStore((s) => s.toolDrawer)
  const accountsOpen = useStore((s) => s.accountsOpen)
  const providersOpen = useStore((s) => s.providersOpen)
  const projectDialog = useStore((s) => s.projectDialog)
  const marketplaceOpen = useWindows((s) => !!s.open.marketplace)
  const updateOpen = useWindows((s) => !!s.open.update)
  const addonSettingsOpen = useWindows((s) => !!s.open['addon-settings'])
  const appearanceOpen = useWindows((s) => !!s.open.appearance)
  const storageOpen = useWindows((s) => !!s.open.storage)
  const gitOpen = useWindows((s) => !!s.open.git)
  const lightbox = useStore((s) => s.lightbox)

  useEffect(() => {
    initTelegram()
    applyTheme()
    watchSystemTheme(() => {})
    checkAuth()
  }, [])

  // Заставка из index.html стоит, пока не ясно, вошёл ли пользователь.
  useLayoutEffect(() => { if (auth !== 'unknown') document.getElementById('splash')?.remove() }, [auth])

  useEffect(() => { if (auth === 'in') { void loadAddons(); void loadArgus() } }, [auth])

  // системная кнопка «Назад» в Telegram закрывает открытую панель
  useEffect(() => {
    if (lightbox) setBackButton(closeLightbox)
    else if (projectDialog) setBackButton(closeProjectDialog)
    else if (providersOpen) setBackButton(() => toggleProviders(false))
    else if (accountsOpen) setBackButton(() => toggleAccounts(false))
    else if (addonSettingsOpen) setBackButton(() => closeWindow('addon-settings'))
    else if (updateOpen) setBackButton(() => closeWindow('update'))
    else if (appearanceOpen) setBackButton(() => closeWindow('appearance'))
    else if (storageOpen) setBackButton(() => closeWindow('storage'))
    else if (marketplaceOpen) setBackButton(() => closeWindow('marketplace'))
    else if (sidebar) setBackButton(() => toggleSidebar(false))
    else if (toolDrawer) setBackButton(() => toggleToolDrawer(false))
    else if (activeTool) setBackButton(closeTool)
    else setBackButton(null)
  }, [sidebar, toolDrawer, lightbox, accountsOpen, providersOpen, marketplaceOpen, updateOpen, addonSettingsOpen, appearanceOpen, storageOpen, activeTool, projectDialog])

  useEffect(() => {
    const running = view?.state.running
    document.title = running ? `✻ ${view?.engine === 'codex' ? 'Codex' : view?.engine === 'api' ? 'API' : 'Claude'} работает…` : 'OMNEX'
  }, [view?.state.running, view?.engine])

  if (auth === 'unknown') return null
  if (auth === 'out') return <Login />

  return (
    <div className="app-shell flex h-full overflow-hidden" data-layout={shell ? '' : undefined} style={{
      '--content-width': contentWidthCss(widthMode, contentWidth, widthPercent),
      ...shell && { '--layout-areas': shell.areas, '--layout-columns': shell.columns, '--layout-rows': shell.rows },
    } as CSSProperties}>
      <Sidebar onNew={startSession} />
      {accountsOpen && <Accounts onClose={() => toggleAccounts(false)} />}
      {providersOpen && <Providers onClose={() => toggleProviders(false)} />}
      <ChatWindows />
      {marketplaceOpen && <Marketplace />}
      {updateOpen ? <UpdateDialog /> : <UpdateToast />}
      {addonSettingsOpen && <AddonSettings />}
      {appearanceOpen && <Appearance />}
      {storageOpen && <ChatStorage />}
      {projectDialog && <ProjectDialog key={projectDialog.id || 'new'} />}
      {gitOpen && <Suspense fallback={null}><GitClient /></Suspense>}
      <main ref={main} className="app-main flex min-w-0 flex-1">
        {page === 'jobs' ? <Jobs /> : page === 'scenarios' ? <Suspense fallback={null}><Scenarios /></Suspense> : page === 'office' ? <Office /> : page === 'skills' || page === 'agents' ? <Skills key={`${page}:${engine}`} mode={page} /> : current && view ? <Chat view={view} /> : <Welcome onNew={startSession} />}
        {mainSize.width >= 600 && page !== 'office' && !welcome && showResizer && widthMode !== 'full' && (widthMode === 'percent'
          ? <ResizeHandle label="Ширина области содержимого" value={Math.round(mainSize.width * widthPercent / 100)} min={Math.round(mainSize.width * PERCENT.min / 100)} max={mainSize.width} scale={2} onChange={(width) => setWidthPercent(width / mainSize.width * 100)} onReset={() => setWidthPercent(PERCENT.default)} className="content-width-resizer" />
          : <ResizeHandle label="Ширина области содержимого" value={Math.min(contentWidth, mainSize.width)} min={Math.min(480, mainSize.width)} max={mainSize.width} scale={2} onChange={(width) => setPanelSize('content', width)} onReset={() => resetPanelSize('content')} className="content-width-resizer" />)}
      </main>
      <WorkspaceTools />
      <Lightbox />
      {toastMessage && (
        <div role="status" className="fixed top-3 left-1/2 z-50 flex w-max max-w-[calc(100vw-24px)] -translate-x-1/2 items-center gap-3 rounded-lg border border-line bg-surface px-4 py-2 text-sm shadow-xl">
          <span className="min-w-0">{toastMessage.text}</span>
          {toastMessage.action && (
            <button
              onClick={() => { toastMessage.action!.run(); closeToast() }}
              className="-my-1 shrink-0 rounded-md px-2 py-1 font-medium text-accent hover:bg-surface2"
            >
              {toastMessage.action.label}
            </button>
          )}
        </div>
      )}
    </div>
  )
}
