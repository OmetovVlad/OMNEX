import { AlarmClock, ArchiveRestore, ArrowUpCircle, Bot, Building2, ChevronLeft, ChevronRight, ChevronsUpDown, ChevronUp, Clock, FolderOpen, FolderPlus, HardDrive, Pencil, Settings2, Sparkles, KeyRound, ListFilter, LogOut, MoreHorizontal, Palette, Plus, Search, SquarePen, Store, Trash2, UsersRound, Workflow, X } from '../lib/icons'
import { isMobile, useScrollLock } from './Sheet'
import { Dropdown, MenuDivider, MenuItem, MenuLabel } from './Dropdown'
import type { AgentNode, Project, SessionInfo } from '../types'
import { isActive, listSessionAgents, STATUS_LABEL, useAgents } from '../agents'
import { ProjectAvatar } from './ProjectAvatar'
import { AccountAvatar } from './AccountAvatar'
import { AccountUsage } from './Limits'
import { AwaitingBadge } from './AwaitingBadge'
import { UnreadBadge } from './UnreadBadge'
import { useEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import { ResizeHandle } from './ResizeHandle'
import { clampSize } from '../lib/layout'
import { resetPanelSize, setPanelSize, useLayout } from '../lib/layout-store'
import { useElementSize } from '../lib/use-element-size'
import { resizeEdge, useShellLayout } from '../lib/theme-layout'
import { openWindow } from '../lib/windows'
import { NAV_ITEMS, useAppearance, visibleItems } from '../lib/appearance'
import { foldPath, plural, timeAgo, when } from '../lib/format'
import { inTelegram } from '../lib/telegram'
import { availableReleases, isUpdating, openUpdate, useUpdate } from '../update'
import { useAnyRunning, useWaitingCount } from '../scenarios/store'
import { accountLabel, AGENT_ENGINES, ENGINE_NAME, folderLabel, primaryFolder, sessionFolder, visibleSessions } from '../lib/sessions'
import { closeTool, deleteSession, logout, newSession, openProjectDialog, removeProject, renameSession, restoreProject, setEngine, openAgents, openJobs, openScenarios, openOffice, openSessionAgent, openSkills, select, setChatFilter, setDefaultAccount, setSessionFolder, toast, toggleAccounts, toggleProviders, toggleSidebar, useAwaitingChats, useChatSessions, useStore } from '../store'
import { FolderPicker } from './FolderPicker'

const MENU_ROW = 'flex w-full items-center gap-2.5 px-4 py-3 text-left hover:bg-surface2 md:mx-1 md:w-[calc(100%-0.5rem)] md:rounded-md md:px-2.5 md:py-[7px]'

/** Время для узкой колонки в списке чатов: «сейчас», «5 мин», «3 ч», «2 д», «12.11». */
const NAV = 'flex w-full items-center gap-2.5 rounded-md px-2 py-[6px] max-md:py-2 text-[13px] hover:bg-surface hover:text-fg'

/** Папка чата для сравнения с основной папкой проекта (на Windows без учёта регистра). */
const foldSession = (session: SessionInfo) => {
  const folder = sessionFolder(session)
  return folder ? foldPath(folder) : null
}

function shortAgo(ms: number | null | undefined) {
  if (!ms) return ''
  const s = Math.max(0, (Date.now() - ms) / 1000)
  if (s < 60) return 'сейчас'
  if (s < 7 * 86400) return timeAgo(ms)
  return new Date(ms).toLocaleDateString('ru-RU', { day: '2-digit', month: '2-digit' })
}

/** Квадратная кнопка-иконка с подсказкой; на телефоне крупнее — под палец. */
function IconButton({ label, hotkey, onClick, children }: { label: string; hotkey?: string; onClick: () => void; children: ReactNode }) {
  return (
    <button
      onClick={onClick}
      aria-label={label}
      title={hotkey ? `${label} (${hotkey})` : label}
      className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg text-muted hover:bg-surface2 hover:text-fg md:h-8 md:w-8"
    >
      {children}
    </button>
  )
}

/** Значок в шапке, пока есть новая версия или идёт обновление. */
function UpdateButton() {
  const status = useUpdate((s) => s.status)
  const working = isUpdating(status)
  if (!availableReleases(status).length && !working) return null
  return (
    <IconButton label={working ? 'Идёт обновление' : 'Доступны обновления'} onClick={openUpdate}>
      <span className="relative">
        <ArrowUpCircle size={17} className={working ? 'animate-pulse text-accent' : 'text-accent'} />
        {!working && <span aria-hidden="true" className="absolute -top-0.5 -right-0.5 h-2 w-2 rounded-full bg-accent ring-2 ring-surface" />}
      </span>
    </IconButton>
  )
}

/** «…» у проекта в списке: настроить папки или убрать его из панели. Файлы на диске не удаляются. */
function ProjectMenu({ project }: { project: Project }) {
  const [open, setOpen] = useState(false)
  const btn = useRef<HTMLButtonElement>(null)
  return (
    <>
      <button
        ref={btn}
        onClick={() => setOpen(!open)}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={`Действия с проектом ${project.name}`}
        title="Ещё"
        className={`mr-1 rounded-sm p-1 text-faint hover:bg-surface2 hover:text-fg ${open ? 'bg-surface2 text-fg' : 'md:opacity-0 md:group-hover:opacity-100 md:focus-visible:opacity-100'}`}
      >
        <MoreHorizontal size={14} />
      </button>
      {open && (
        <Dropdown anchor={btn} onClose={() => setOpen(false)} align="end" width={256} title={project.name}>
          <MenuItem
            icon={<Settings2 size={16} className="text-muted" />}
            label="Настроить проект…"
            hint="название и папки"
            onClick={() => {
              setOpen(false)
              openProjectDialog(project.id)
            }}
          />
          <MenuItem
            icon={<Trash2 size={16} />}
            danger
            label="Убрать из списка"
            hint="Папки и история чатов не удаляются"
            onClick={() => {
              setOpen(false)
              removeProject(project.id).catch((e) => toast(e.message))
            }}
          />
        </Dropdown>
      )}
    </>
  )
}

/** «…» у чата в списке: привязать к проекту или папке, переименовать, удалить. */
function ChatMenu({ session }: { session: SessionInfo }) {
  const [open, setOpen] = useState<false | 'menu' | 'project' | 'folder'>(false)
  const btn = useRef<HTMLButtonElement>(null)
  const projects = useStore((s) => s.projects)
  const folder = sessionFolder(session)
  const close = () => setOpen(false)
  const visible = projects.filter((project) => !project.hidden)
  const bindProject = (project: Project) => {
    close()
    setSessionFolder(session.id, primaryFolder(project), project.id).catch((e) => toast(e.message))
  }
  return (
    <>
      <button
        ref={btn}
        onClick={() => setOpen(open ? false : 'menu')}
        aria-haspopup="menu"
        aria-expanded={!!open}
        aria-label={`Действия с чатом «${session.title}»`}
        title="Ещё"
        className={`shrink-0 self-center rounded-sm p-1 text-faint hover:bg-surface2 hover:text-fg md:opacity-0 md:group-hover:opacity-100 md:focus-visible:opacity-100 ${open ? 'bg-surface2 text-fg md:opacity-100' : ''}`}
      >
        <MoreHorizontal size={14} />
      </button>
      {open === 'menu' && (
        <Dropdown anchor={btn} onClose={close} align="end" width={256} title={session.title}>
          <MenuItem
            icon={<FolderPlus size={16} className="text-muted" />}
            label={session.projectId ? 'Переместить в проект…' : 'Добавить в проект…'}
            onClick={() => setOpen('project')}
          />
          <MenuItem
            icon={<FolderOpen size={16} className="text-muted" />}
            label="Привязать папку…"
            onClick={() => setOpen('folder')}
          />
          <MenuDivider />
          <MenuItem
            icon={<Pencil size={16} className="text-muted" />}
            label="Переименовать"
            onClick={async () => {
              close()
              const title = prompt('Название сессии', session.title)
              if (title?.trim()) await renameSession(session.id, title.trim()).catch((e) => toast(e.message))
            }}
          />
          <MenuItem
            icon={<Trash2 size={16} />}
            label="Удалить"
            danger
            onClick={async () => {
              close()
              if (confirm(session.unified ? 'Удалить чат из Web? Исходные сессии агентов сохранятся.' : session.engine === 'codex' ? 'Удалить сессию Codex из Web? Исходный тред CLI сохранится.' : 'Удалить сессию? История будет удалена и из Claude Code.'))
                await deleteSession(session.id).catch((e) => toast(e.message))
            }}
          />
        </Dropdown>
      )}
      {open === 'project' && (
        <Dropdown anchor={btn} onClose={close} align="end" width={272} title={session.projectId ? 'Переместить в проект' : 'Добавить в проект'}>
          {visible.map((project) => (
            <MenuItem
              key={project.id}
              icon={<ProjectAvatar name={project.name} size={18} />}
              label={project.name}
              hint={project.folders.map((item) => item.path).join(' · ')}
              selected={session.projectId === project.id}
              onClick={() => bindProject(project)}
            />
          ))}
          {visible.length === 0 && <div className="px-4 py-3 text-sm text-faint md:px-3 md:py-2">Проектов пока нет</div>}
          <MenuDivider />
          <MenuItem
            icon={<Plus size={16} className="text-muted" />}
            label="Новый проект…"
            onClick={() => { close(); openProjectDialog(null) }}
          />
        </Dropdown>
      )}
      {open === 'folder' && (
        <FolderPicker
          anchor={btn}
          selected={folder}
          selectedProject={session.projectId ?? null}
          onClose={close}
          onPick={async (path, _files, projectId) => { await setSessionFolder(session.id, path, projectId ?? null) }}
        />
      )}
    </>
  )
}

/** Убранные из панели проекты: их можно вернуть (например, если убрали по ошибке). */
function useRemovedProjects() {
  const projects = useStore((s) => s.projects)
  const chats = useChatSessions()
  return useMemo(() => {
    const counts = new Map<string, number>()
    for (const s of chats) if (s.projectId) counts.set(s.projectId, (counts.get(s.projectId) || 0) + 1)
    return projects
      .filter((project) => project.hidden)
      .map((project) => ({ ...project, count: counts.get(project.id) || 0 }))
      .sort((a, b) => (b.hiddenAt || 0) - (a.hiddenAt || 0))
  }, [projects, chats])
}

/** Вход в «Офис агентов»: сколько агентов работает и ждёт ответа прямо сейчас. */
function OfficeLink({ active }: { active: boolean }) {
  const counts = useStore((s) => {
    let working = 0, waiting = 0
    for (const a of Object.values(s.office.agents)) {
      if (a.running) working++
      if (a.phase === 'waiting') waiting++
    }
    return `${working}:${waiting}`
  })
  const [working, waiting] = counts.split(':').map(Number)
  return (
    <button
      onClick={openOffice}
      className={`${NAV} ${active ? 'bg-surface2 text-fg' : 'text-muted'}`}
    >
      <Building2 size={16} /> Офис агентов
      <span className="meta ml-auto flex items-center gap-1.5">
        {waiting > 0 && <span className="text-warn" title="Ждут вашего ответа">!{waiting}</span>}
        {working > 0 && <span className="text-ok" title="Агентов работает">{working}</span>}
      </span>
    </button>
  )
}

function AccountMenu() {
  const accounts = useStore((s) => s.accounts)
  const defaults = useStore((s) => s.defaultAccount)
  const chatFilter = useStore((s) => s.chatFilter)
  const [open, setOpen] = useState(false)
  const [showRemoved, setShowRemoved] = useState(false)
  const removedProjects = useRemovedProjects()
  const btn = useRef<HTMLButtonElement>(null)
  const engine = useStore((s) => s.engine)
  const current = accounts.find((a) => a.id === defaults[engine])
  const name = current ? accountLabel(current) : ENGINE_NAME[engine]
  const onlyMine = chatFilter === 'profile'
  const update = useUpdate((s) => s.status)
  const releases = availableReleases(update)
  const updateHint = isUpdating(update) ? 'идёт установка' : releases.length ? releases.map((r) => r.name).join(', ') : 'OMNEX, агенты и дополнения'
  const close = () => { setOpen(false); setShowRemoved(false) }
  const go = (fn: () => void) => () => { close(); fn() }
  return (
    <div className="min-w-0 flex-1">
      <button
        ref={btn}
        onClick={() => (open ? close() : setOpen(true))}
        aria-haspopup="menu"
        aria-expanded={open}
        title={`${ENGINE_NAME[engine]} · ${name}`}
        className={`flex w-full items-center gap-2.5 rounded-lg px-2 py-1.5 text-left hover:bg-surface ${open ? 'bg-surface' : ''}`}
      >
        <AccountAvatar name={name} />
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[13px] font-medium leading-tight">{name}</span>
          <span className="meta block truncate leading-tight">{ENGINE_NAME[engine]}{current ? ' · по умолчанию' : ''}</span>
        </span>
        <ChevronsUpDown size={14} className="shrink-0 text-faint" />
      </button>
      {open && (
        <Dropdown anchor={btn} onClose={close} side="top" width={288} title={showRemoved ? 'Удалённые проекты' : undefined}>
          {showRemoved ? <>
            <MenuItem icon={<ChevronLeft size={16} className="text-muted" />} label="Назад" onClick={() => setShowRemoved(false)} />
            <MenuDivider />
            {removedProjects.map((project) => (
              <MenuItem
                key={project.id}
                icon={<ProjectAvatar name={project.name} size={18} />}
                label={project.name}
                hint={`${folderLabel(project.folders[0]?.path ?? null)}${project.count ? ` · ${project.count} ${plural(project.count, 'чат', 'чата', 'чатов')}` : ''}`}
                right={<span className="shrink-0 text-xs text-muted">Вернуть</span>}
                onClick={() => restoreProject(project.id).catch((e) => toast(e.message))}
              />
            ))}
            {removedProjects.length === 0 && <div className="px-4 py-3 text-sm text-faint md:px-3 md:py-2">Удалённых проектов нет</div>}
          </> : <>
          <MenuLabel>Аккаунт по умолчанию</MenuLabel>
          {AGENT_ENGINES.flatMap((provider) => {
            // Аккаунт без завершённого входа выбрать нельзя; API-провайдеры видны как есть.
            const choices = accounts.filter((a) => a.engine === provider && (provider === 'api' || a.status === 'ok' || a.isDefault))
            if (!choices.length) return provider === 'api' ? [] : [<MenuItem key={provider} icon={<AccountAvatar name={ENGINE_NAME[provider]} size={22} />} label={ENGINE_NAME[provider]}
              selected={engine === provider} onClick={() => { setEngine(provider); setOpen(false) }} />]
            return choices.map((a) => <MenuItem key={a.id} icon={<AccountAvatar name={accountLabel(a)} size={22} />} label={accountLabel(a)}
              hint={provider === 'api' ? a.base_url?.replace(/^https?:\/\//, '') || 'API-провайдер' : ENGINE_NAME[provider]}
              selected={engine === provider && a.isDefault} right={provider === 'api' ? undefined : <AccountUsage account={a} compact />} onClick={() => {
                setOpen(false)
                setDefaultAccount(provider, a.id).then(() => setEngine(provider)).catch((e) => toast(e.message))
              }} />)
          })}
          <MenuItem icon={<Plus size={16} className="text-muted" />} label="Добавить аккаунт…" onClick={go(() => toggleAccounts(true))} />
          <MenuDivider />
          <MenuLabel>Настройки</MenuLabel>
          <MenuItem icon={<UsersRound size={16} className="text-muted" />} label="Аккаунты" hint="вход, лимиты, статус" onClick={go(() => toggleAccounts(true))} />
          <MenuItem icon={<KeyRound size={16} className="text-muted" />} label="API-провайдеры" hint="tooken.club, OpenRouter и другие" onClick={go(() => toggleProviders(true))} />
          <MenuItem icon={<ArrowUpCircle size={16} className="text-muted" />} label="Обновления" hint={updateHint}
            right={releases.length > 0 ? <span aria-hidden="true" className="h-2 w-2 shrink-0 rounded-full bg-accent" /> : undefined} onClick={go(openUpdate)} />
          <button
            role="menuitemcheckbox"
            aria-checked={onlyMine}
            onClick={() => setChatFilter(onlyMine ? 'all' : 'profile')}
            className={MENU_ROW}
          >
            <ListFilter size={16} className="shrink-0 text-muted" />
            <span className="min-w-0 flex-1 text-[15px] md:text-sm">Только чаты аккаунта</span>
            <span className={`relative h-5 w-9 shrink-0 rounded-full transition-colors ${onlyMine ? 'bg-accent' : 'bg-line'}`}>
              <span className={`absolute top-0.5 h-4 w-4 rounded-full bg-white shadow transition-all ${onlyMine ? 'left-[18px]' : 'left-0.5'}`} />
            </span>
          </button>
          {removedProjects.length > 0 && (
            <MenuItem
              icon={<ArchiveRestore size={16} className="text-muted" />}
              label="Удалённые проекты"
              right={<span className="meta shrink-0">{removedProjects.length}</span>}
              onClick={() => setShowRemoved(true)}
            />
          )}
          <MenuItem icon={<Palette size={16} className="text-muted" />} label="Оформление" hint="тема, ширина, панели" onClick={go(() => { toggleSidebar(false); openWindow('appearance') })} />
          <MenuItem icon={<HardDrive size={16} className="text-muted" />} label="Хранилище чатов" hint="папка истории, перенос на другой диск" onClick={go(() => { toggleSidebar(false); openWindow('storage') })} />
          {!inTelegram && <>
            <MenuDivider />
            <MenuItem icon={<LogOut size={16} className="text-muted" />} label="Выйти" onClick={go(logout)} />
          </>}
          </>}
        </Dropdown>
      )}
    </div>
  )
}

function ChatBranch({ session, selected, children }: { session: SessionInfo; selected: boolean; children: ReactNode }) {
  const { id: sid, title } = session
  const [expanded, setExpanded] = useState(false)
  const [snapshot, setSnapshot] = useState<AgentNode[]>()
  const [error, setError] = useState(false)
  const live = useAgents((s) => s.nodes[sid])
  const focused = useAgents((s) => s.focus?.sid === sid ? s.focus.id : null)
  const panelOpen = useStore((s) => s.activeTool === 'agents')
  const connection = useStore((s) => s.conn)
  const activity = useStore((s) => s.office.agents[sid]?.subagents
    .filter((node) => node.kind === 'agent')
    .map((node) => `${node.id}:${node.status}`).join(',') || '')
  const subscribed = selected && live !== undefined
  const liveAgents = useMemo(() => live && Object.values(live).filter((node) => node.kind === 'agent'), [live])
  const hasAgents = session.has_subagents || !!liveAgents?.length || !!snapshot?.length || !!activity
  const nodes = subscribed ? liveAgents : snapshot ?? liveAgents
  const branchId = `chat-branch-${sid}`

  useEffect(() => {
    if (!expanded || subscribed) return
    const request = new AbortController()
    listSessionAgents(sid, request.signal).then((nodes) => {
      if (request.signal.aborted) return
      setSnapshot(nodes)
      setError(false)
    }).catch(() => { if (!request.signal.aborted) setError(true) })
    return () => request.abort()
  }, [expanded, subscribed, sid, activity, connection])

  const byParent = useMemo(() => {
    const branches = new Map<string | null, AgentNode[]>()
    const ids = new Set(nodes?.map((node) => node.id))
    for (const node of [...(nodes || [])].sort((a, b) => (b.started ?? 0) - (a.started ?? 0))) {
      const parent = node.parent && ids.has(node.parent) ? node.parent : null
      const siblings = branches.get(parent) ?? []
      siblings.push(node)
      branches.set(parent, siblings)
    }
    return branches
  }, [nodes])

  const renderAgents = (parent: string | null): ReactNode => byParent.get(parent)?.map((node) => {
    const active = selected && panelOpen && focused === node.id
    const label = node.description && !node.description.startsWith('/root/') ? node.description : node.name
    return (
      <div key={node.id}>
        <button type="button" onClick={() => openSessionAgent(sid, node.id)} aria-current={active || undefined}
          title={`${label}\n${node.name} · ${STATUS_LABEL[node.status]}`}
          className={`flex w-full min-w-0 items-center gap-1.5 rounded-md px-2 py-1 text-left max-md:py-2 ${active ? 'bg-surface2 text-fg' : 'text-muted hover:bg-surface hover:text-fg'}`}>
          <Bot size={13} className="shrink-0 text-faint" />
          <span className="min-w-0 flex-1 truncate text-xs">{label}</span>
          {isActive(node) && <span className="spin-star shrink-0 text-sm leading-none text-accent" title={STATUS_LABEL[node.status]}>✻</span>}
        </button>
        {byParent.has(node.id) && <div className="ml-3 border-l border-line pl-1">{renderAgents(node.id)}</div>}
      </div>
    )
  })

  return (
    <div>
      <div className="flex items-start">
        {hasAgents && (
          <button type="button" onClick={() => { setError(false); setExpanded(!expanded) }}
            aria-label={`Субагенты чата «${title}»`} aria-expanded={expanded} aria-controls={branchId}
            className="flex h-[30px] w-6 shrink-0 items-center justify-center rounded-md text-faint hover:bg-surface hover:text-fg max-md:h-9 max-md:w-8">
            <ChevronRight size={14} className={`transition-transform ${expanded ? 'rotate-90' : ''}`} />
          </button>
        )}
        {children}
      </div>
      {hasAgents && expanded && (
        <div id={branchId} className="mb-1 ml-3 border-l border-line pl-2">
          {nodes?.length ? renderAgents(null) : (
            <div className="px-2 py-1 text-xs text-faint">
              {error ? 'Не удалось загрузить субагентов' : nodes ? 'Субагентов пока нет' : 'Загружаем субагентов…'}
            </div>
          )}
        </div>
      )}
    </div>
  )
}

export function Sidebar({ onNew }: { onNew: () => void }) {
  const panel = useRef<HTMLElement>(null)
  const available = useElementSize(panel, { parent: true })
  const savedWidth = useLayout((s) => s.sizes.sidebar)
  const maxWidth = Math.max(220, Math.min(480, available.width * .35))
  const panelWidth = clampSize(savedWidth, { min: 220, max: maxWidth })
  // Раскладка темы может поставить меню справа, сверху или снизу; сверху и снизу ручка меняет высоту.
  const place = useShellLayout()?.places.sidebar
  const horizontal = place === 'top' || place === 'bottom'
  const savedHeight = useLayout((s) => s.sizes.sidebarHeight)
  const maxHeight = Math.max(140, available.height * .5)
  const panelHeight = clampSize(savedHeight, { min: 140, max: maxHeight })
  const sessions = useStore((s) => s.sessions)
  const chats = useChatSessions()
  const running = useStore((s) => s.running)
  const awaiting = useAwaitingChats()
  const unread = useStore((s) => s.unread)
  const limitWaits = useStore((s) => s.limitWaits)
  const current = useStore((s) => s.current)
  const focusedAgent = useAgents((s) => s.focus?.sid === current ? s.focus.id : null)
  const agentPanelOpen = useStore((s) => s.activeTool === 'agents')
  const open = useStore((s) => s.sidebar)
  useScrollLock(open && isMobile())
  const page = useStore((s) => s.page)
  const navPrefs = useAppearance((s) => s.nav)
  const recentChats = useAppearance((s) => s.recentChats)
  const jobs = useStore((s) => s.jobs)
  const accounts = useStore((s) => s.accounts)
  const chatFilter = useStore((s) => s.chatFilter)
  const engine = useStore((s) => s.engine)
  const account = useStore((s) => s.defaultAccount[engine])
  const selectedAccount = accounts.find((a) => a.id === account)
  const filterLabel = selectedAccount ? `${ENGINE_NAME[engine]} · ${accountLabel(selectedAccount)}` : ENGINE_NAME[engine]
  const [q, setQ] = useState('')
  const [searching, setSearching] = useState(false)
  const searchInput = useRef<HTMLInputElement>(null)
  const closeSearch = () => { setQ(''); setSearching(false) }
  const startSearch = () => {
    toggleSidebar(true)
    setSearching(true)
    searchInput.current?.focus()
    searchInput.current?.select()
  }
  const onNewRef = useRef(onNew)
  useEffect(() => { onNewRef.current = onNew }, [onNew])
  // Ctrl+K — поиск чатов, Ctrl+Shift+O или Alt+N — новая сессия. e.code — чтобы работало и в русской раскладке.
  // Ctrl+Shift+O браузеры часто забирают себе (Edge — «Избранное», Chrome — закладки), поэтому есть Alt+N.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented) return
      if (e.altKey && !e.ctrlKey && !e.metaKey && !e.shiftKey && e.code === 'KeyN') {
        e.preventDefault()
        onNewRef.current()
        return
      }
      if (!(e.ctrlKey || e.metaKey) || e.altKey) return
      if (e.code === 'KeyK' && !e.shiftKey) {
        e.preventDefault()
        startSearch()
      } else if (e.code === 'KeyO' && e.shiftKey) {
        e.preventDefault()
        onNewRef.current()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])
  const [collapsed, setCollapsed] = useState<Set<string>>(() => new Set(JSON.parse(localStorage.getItem('collapsed') || '[]')))
  const [expandedHistory, setExpandedHistory] = useState<Set<string>>(() => new Set())
  useEffect(() => localStorage.setItem('collapsed', JSON.stringify([...collapsed])), [collapsed])

  // чаты запусков заданий: в общем списке их нет, их активность видна на кнопке «Задания»
  const jobSids = useMemo(() => {
    const ids = new Set<string>()
    for (const j of jobs) for (const r of j.runs) if (r.sid) ids.add(r.sid)
    const shown = new Set(chats.map((s) => s.id))
    for (const s of sessions) if (!shown.has(s.id) && !s.scenario) ids.add(s.id)
    return ids
  }, [jobs, sessions, chats])
  // чаты шагов сценариев живут в разделе «Сценарии»
  const scenarioSids = useMemo(() => new Set(sessions.filter((s) => s.scenario).map((s) => s.id)), [sessions])
  const scenariosWaiting = useWaitingCount()
  const scenariosBusy = useAnyRunning()
  const inScenarios = page === 'scenarios' || (page === 'chat' && !!current && scenarioSids.has(current))
  const jobsBusy = [...jobSids].some((id) => running.has(id))
  const jobsUnread = [...jobSids].some((id) => unread.has(id) && !running.has(id))
  const inJobs = page === 'jobs' || (page === 'chat' && !!current && jobSids.has(current))

  // Сверху секция «Проекты» (чаты с projectId), ниже — «Чаты»: простой чат или чат с папкой без проекта.
  // Скрытые проекты и их чаты из панели убраны; вернуть их можно в меню аккаунта.
  const projects = useStore((s) => s.projects)
  const projectById = useMemo(() => new Map(projects.map((project) => [project.id, project])), [projects])
  const listed = useMemo(() => {
    const standalone: SessionInfo[] = []
    const byProject = new Map<string, SessionInfo[]>()
    for (const session of visibleSessions(chats, chatFilter, engine, account)) {
      const project = session.projectId ? projectById.get(session.projectId) : undefined
      if (!project) {
        standalone.push(session)
        continue
      }
      if (project.hidden) continue
      const items = byProject.get(project.id) || []
      items.push(session)
      byProject.set(project.id, items)
    }
    return { standalone, byProject }
  }, [chats, chatFilter, engine, account, projectById])
  const groups = useMemo(() => projects
    .filter((project) => !project.hidden)
    .map((project) => {
      const items = listed.byProject.get(project.id) || []
      // Порядок — по последнему чату; у проекта без чатов — по времени создания, новый проект сверху.
      const updated = items[0]?.updated || project.createdAt || 0
      return { project, key: `project:${project.id}`, items, updated }
    })
    .sort((a, b) => b.updated - a.updated), [projects, listed])

  // проект открытой сессии всегда развёрнут
  const currentSession = chats.find((s) => s.id === current)
  const currentKey = currentSession?.projectId && projectById.has(currentSession.projectId) ? `project:${currentSession.projectId}` : null
  useEffect(() => {
    if (!currentKey) return
    setCollapsed((previous) => {
      if (!previous.has(currentKey)) return previous
      const next = new Set(previous)
      next.delete(currentKey)
      return next
    })
  }, [current, currentKey])

  const toggle = (key: string) => {
    const next = new Set(collapsed)
    if (next.has(key)) next.delete(key)
    else next.add(key)
    setCollapsed(next)
  }

  const toggleHistory = (key: string) => setExpandedHistory((previous) => {
    const next = new Set(previous)
    if (next.has(key)) next.delete(key)
    else next.add(key)
    return next
  })

  const query = q.trim().toLowerCase()
  const matchesChat = (s: SessionInfo) => !query || s.title.toLowerCase().includes(query)
  const standalone = listed.standalone.filter((s) => matchesChat(s) || (!!query && folderLabel(sessionFolder(s)).toLowerCase().includes(query)))
  const visible = groups
    .map((g) => ({ ...g, shown: query ? g.items.filter(matchesChat) : g.items }))
    .filter((g) => !query || g.shown.length > 0 || g.project.name.toLowerCase().includes(query)
      || g.project.folders.some((folder) => folder.path.toLowerCase().includes(query)))

  const renderChat = (s: SessionInfo, showFolder = false) => {
    const provider = chatFilter === 'profile' && s.engines?.includes(engine) ? engine : s.engine || 'claude'
    const owner = (e: typeof provider) => accounts.find((a) => a.id === (s.accounts?.[e] ?? (e === 'claude' ? s.profile : null)))
    const agent = (s.engines || [provider]).map((e) => {
      const account = owner(e)
      return account ? `${ENGINE_NAME[e]} · ${accountLabel(account)}` : ENGINE_NAME[e]
    }).join(' / ')
    const folder = sessionFolder(s)
    // у чатов вне проекта и в проектах из нескольких папок подпись — папка, иначе аккаунт агента
    const tag = showFolder && folder ? folderLabel(folder) : owner(provider)?.name || ENGINE_NAME[provider]
    const selected = current === s.id
    const selectedChat = selected && !(agentPanelOpen && focusedAgent)
    const isUnread = unread.has(s.id)
    const wait = running.has(s.id) ? undefined : limitWaits[s.id]
    return (
      <ChatBranch key={s.id} session={s} selected={selected}>
        <div className="group flex min-w-0 flex-1 items-start">
          <button type="button"
            onClick={() => select(s.id)}
            aria-current={selectedChat || undefined}
            title={`${s.title}\n${agent} · ${timeAgo(s.updated)}${folder ? `\n${folder}` : ''}${wait ? `\nЛимит исчерпан, продолжит ${when(wait.until)}` : ''}${awaiting.has(s.id) ? '\nЖдёт субагента' : ''}`}
            className={`mb-px flex min-w-0 flex-1 items-center gap-2 rounded-md px-2 py-[5px] text-left max-md:py-2 ${selectedChat ? 'bg-surface2' : 'hover:bg-surface'}`}
          >
            {s.unsent && <Pencil size={12} aria-label="Не отправлено" className="shrink-0 text-faint" />}
            <span className={`min-w-0 flex-1 truncate text-[13px] ${isUnread ? 'font-semibold text-fg' : selected ? 'text-fg' : 'text-fg/75'}`}>{s.title}</span>
            {tag && <span className="meta max-w-[38%] shrink-0 truncate text-[10.5px]">{tag}</span>}
            {wait && <Clock size={12} aria-label="Ждёт сброса лимита" className="shrink-0 text-warn" />}
            {awaiting.has(s.id) && <AwaitingBadge />}
            <span className="flex min-w-9 shrink-0 items-center justify-end whitespace-nowrap text-[11px] tabular-nums text-faint">
              {running.has(s.id)
                ? <span className="spin-star text-sm leading-none text-accent" title="Работает">✻</span>
                : isUnread ? <UnreadBadge /> : shortAgo(s.updated)}
            </span>
          </button>
          {!s.unsent && <ChatMenu session={s} />}
        </div>
      </ChatBranch>
    )
  }

  return (
    <>
      {open && <div className="drawer-backdrop fixed inset-0 z-30 bg-black/50 md:hidden" onClick={() => toggleSidebar(false)} />}
      <aside
        ref={panel}
        data-place={place}
        style={{ '--sidebar-width': `${panelWidth}px`, '--sidebar-height': `${panelHeight}px` } as CSSProperties}
        className={`app-sidebar fixed inset-y-0 left-0 z-40 flex flex-col border-r border-line/60 bg-side transition-transform md:relative md:translate-x-0 ${open ? 'translate-x-0' : '-translate-x-full'}`}
      >
        <div className="pt-safe flex h-12 shrink-0 items-center gap-1 border-b border-line/60 px-2">
          {searching ? (
            <label className="flex h-9 min-w-0 flex-1 items-center gap-2 rounded-lg border border-line bg-surface px-2.5">
              <Search size={15} className="shrink-0 text-muted" />
              <input
                ref={searchInput}
                autoFocus
                aria-label="Поиск чатов"
                className="w-full min-w-0 bg-transparent text-sm outline-none placeholder:text-faint"
                placeholder="Поиск чатов"
                value={q}
                onChange={(e) => setQ(e.target.value)}
                onKeyDown={(e) => e.key === 'Escape' && (e.preventDefault(), closeSearch())}
                onBlur={() => !q && setSearching(false)}
              />
              <button onMouseDown={(e) => e.preventDefault()} onClick={closeSearch} aria-label="Закрыть поиск" title="Закрыть поиск (Esc)" className="shrink-0 rounded-sm p-0.5 text-faint hover:text-fg">
                <X size={15} />
              </button>
            </label>
          ) : (
            <>
              <a
                href="#/"
                aria-label="OMNEX — на главный экран"
                className="flex min-w-0 flex-1 items-center gap-2 rounded-md px-1.5 py-1 hover:bg-surface2 focus-visible:outline-2 focus-visible:outline-accent"
                onClick={(event) => {
                  if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return
                  event.preventDefault()
                  select(null)
                  closeTool()
                }}
              >
                <img src="/logo.png" alt="" width={22} height={22} className="size-[22px] shrink-0" draggable={false} />
                <span className="truncate font-brand text-[13px] font-semibold tracking-[0.1em]">OMNEX</span>
              </a>
              <UpdateButton />
              <IconButton label="Поиск чатов" hotkey="Ctrl+K" onClick={startSearch}><Search size={17} /></IconButton>
              <IconButton label="Новая сессия" hotkey="Alt+N или Ctrl+Shift+O" onClick={onNew}><SquarePen size={17} className="text-accent" /></IconButton>
            </>
          )}
        </div>
        <div className="drawer-scroll flex min-h-0 flex-1 flex-col overflow-y-auto">
        <div className="shrink-0 space-y-0.5 px-2 pt-2 pb-1">
          {visibleItems(NAV_ITEMS, navPrefs).map(({ id }) => {
            if (id === 'jobs') return (
              <button key={id} onClick={openJobs} className={`${NAV} ${inJobs ? 'bg-surface2 text-fg' : 'text-muted'}`}>
                <AlarmClock size={16} /> Задания
                <span className="ml-auto flex items-center gap-1.5">
                  {jobsUnread && !jobsBusy && <UnreadBadge label="Есть непрочитанные запуски заданий" />}
                  {jobsBusy
                    ? <span className="spin-star text-accent" title="Задание выполняется">✻</span>
                    : jobs.length > 0 && <span className="meta" title="Включено заданий">{jobs.filter((j) => j.enabled).length}</span>}
                </span>
              </button>
            )
            if (id === 'scenarios') return (
              <button key={id} onClick={() => openScenarios()} className={`${NAV} ${inScenarios ? 'bg-surface2 text-fg' : 'text-muted'}`}>
                <Workflow size={16} /> Сценарии
                <span className="ml-auto flex items-center gap-1.5">
                  {scenariosBusy && <span className="spin-star text-accent" title="Сценарий выполняется">✻</span>}
                  {scenariosWaiting > 0 && (
                    <span className="min-w-[18px] rounded-full bg-warn/20 px-1.5 text-center text-[11px] font-medium text-warn" title="Прогонов ждут вашего решения">{scenariosWaiting}</span>
                  )}
                </span>
              </button>
            )
            if (id === 'office') return <OfficeLink key={id} active={page === 'office'} />
            if (id === 'skills') return (
              <button key={id} onClick={openSkills} className={`${NAV} ${page === 'skills' ? 'bg-surface2 text-fg' : 'text-muted'}`}>
                <Sparkles size={16} /> Скиллы
              </button>
            )
            if (id === 'agents') return (
              <button key={id} onClick={openAgents} className={`${NAV} ${page === 'agents' ? 'bg-surface2 text-fg' : 'text-muted'}`}>
                <Bot size={16} /> Агенты
              </button>
            )
            return (
              <button key={id} onClick={() => { toggleSidebar(false); openWindow('marketplace') }} className={`${NAV} text-muted`}>
                <Store size={16} /> Маркетплейс
              </button>
            )
          })}
          {chatFilter === 'profile' && (
            <div className="flex items-center gap-1 px-2.5 pt-1 text-[11px] text-faint">
              <span className="min-w-0 truncate">Только чаты {filterLabel}</span>
              <button onClick={() => setChatFilter('all')} className="shrink-0 text-accent hover:underline">показать все</button>
            </div>
          )}
        </div>
        <nav aria-label="Чаты и проекты" className="shrink-0 px-2 pb-2 md:min-h-0 md:flex-1 md:overflow-y-auto">
          <div className="caption flex items-center justify-between pt-3 pb-1.5">
            <span>Проекты</span>
            <button
              type="button"
              onClick={() => openProjectDialog(null)}
              title="Новый проект"
              aria-label="Новый проект"
              className="rounded-sm p-0.5 text-faint hover:bg-surface2 hover:text-fg"
            >
              <Plus size={13} />
            </button>
          </div>
          {visible.map((g) => {
            const isOpen = !!query || !collapsed.has(g.key)
            const busy = g.items.some((s) => running.has(s.id))
            const isAwaiting = !busy && g.items.some((s) => awaiting.has(s.id))
            const hasUnread = !isOpen && g.items.some((s) => unread.has(s.id) && !running.has(s.id))
            const historyOpen = expandedHistory.has(g.key)
            const recent = query ? g.shown : g.items.slice(0, recentChats)
            const older = isOpen && !query ? g.items.slice(recentChats) : []
            const selectedOlder = older.find((s) => s.id === current)
            const hiddenCount = older.length - (selectedOlder ? 1 : 0)
            const hiddenUnread = !historyOpen && older.some((s) => s.id !== current && unread.has(s.id) && !running.has(s.id))
            const primary = primaryFolder(g.project)
            const primaryKey = primary ? foldPath(primary) : null
            const showFolder = g.project.folders.length > 1
            return (
              <div key={g.key} className="mb-1">
                <div className="group flex items-center rounded-md hover:bg-surface">
                  <button onClick={() => toggle(g.key)} aria-expanded={isOpen} className="flex min-w-0 flex-1 items-center gap-2 px-2 py-[5px] text-left">
                    <ProjectAvatar name={g.project.name} />
                    <span className="truncate text-[13px] font-medium text-fg" title={g.project.folders.map((folder) => folder.path).join('\n')}>{g.project.name}</span>
                    <span className="meta shrink-0">{g.items.length}</span>
                    <ChevronRight size={13} className={`shrink-0 text-faint transition-transform ${isOpen ? 'rotate-90 md:opacity-0 md:group-hover:opacity-100' : ''}`} />
                    {busy && <span className="spin-star shrink-0 text-sm leading-none" title="Есть работающие сессии">✻</span>}
                    {isAwaiting && <AwaitingBadge label="Есть чаты, которые ждут субагентов" />}
                    {hasUnread && <UnreadBadge label="Есть непрочитанные ответы" />}
                  </button>
                  <button
                    title={`Новая сессия в проекте «${g.project.name}»`}
                    aria-label={`Новая сессия в проекте «${g.project.name}»`}
                    disabled={!primary}
                    onClick={() => newSession(primary, undefined, [], g.project.id).catch((e) => toast(e.message))}
                    className="rounded-sm p-1 text-faint opacity-100 hover:bg-surface2 hover:text-fg disabled:opacity-40 md:opacity-0 md:group-hover:opacity-100 md:focus-visible:opacity-100"
                  >
                    <Plus size={14} />
                  </button>
                  <ProjectMenu project={g.project} />
                </div>
                {isOpen && (
                  <div className="pl-[18px]">
                    {recent.map((s) => renderChat(s, showFolder && foldSession(s) !== primaryKey))}
                    {!historyOpen && selectedOlder && renderChat(selectedOlder, showFolder && foldSession(selectedOlder) !== primaryKey)}
                    {hiddenCount > 0 && (
                      <button
                        type="button"
                        onClick={() => toggleHistory(g.key)}
                        aria-expanded={historyOpen}
                        className="flex min-h-10 w-full items-center gap-1.5 rounded-md px-2 py-1 text-left text-xs text-faint hover:bg-surface hover:text-fg md:min-h-7"
                      >
                        <ChevronUp size={13} className={`shrink-0 ${historyOpen ? '' : 'rotate-180'}`} />
                        {historyOpen ? 'Свернуть историю' : `Показать ещё ${hiddenCount}`}
                        {hiddenUnread && <UnreadBadge label="Есть непрочитанные ответы" />}
                      </button>
                    )}
                    {historyOpen && older.map((s) => renderChat(s, showFolder && foldSession(s) !== primaryKey))}
                    {g.items.length === 0 && (
                      <div className="px-2 py-1 text-xs text-faint">Чатов пока нет</div>
                    )}
                  </div>
                )}
              </div>
            )
          })}
          {standalone.length > 0 && <>
            <div className="caption pt-3 pb-1.5">Чаты</div>
            {standalone.map((s) => renderChat(s, !!sessionFolder(s)))}
          </>}
          {standalone.length === 0 && visible.length === 0 && (
            <div className="px-3 py-8 text-center text-sm text-faint">
              {query ? 'Ничего не найдено' : chatFilter === 'profile' ? `У ${filterLabel} чатов пока нет` : 'Чатов и проектов пока нет'}
            </div>
          )}
        </nav>
        </div>
        <div className="pb-safe flex shrink-0 items-center border-t border-line/60 px-3 pt-2 md:px-2">
          <AccountMenu />
        </div>
        {horizontal
          ? <ResizeHandle label="Высота бокового меню" edge={resizeEdge(place, 'right')} value={panelHeight} min={140} max={maxHeight} onChange={(height) => setPanelSize('sidebarHeight', height)} onReset={() => resetPanelSize('sidebarHeight')} />
          : <ResizeHandle label="Ширина бокового меню" edge={resizeEdge(place, 'right')} value={panelWidth} min={220} max={maxWidth} onChange={(width) => setPanelSize('sidebar', width)} onReset={() => resetPanelSize('sidebar')} />}
      </aside>
    </>
  )
}
