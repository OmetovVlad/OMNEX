import { AlarmClock, ChevronDown, Clock, FolderOpen, FolderPlus, GitBranch, ListTodo, Menu, MoreHorizontal, Pencil, Plus, Trash2 } from '../lib/icons'
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { ChatContext } from '../lib/chat-context'
import { groupChatItems } from '../lib/chat-items'
import { selectedText } from '../lib/selection'
import { ENGINE_NAME, folderLabel, primaryFolder, projectKey, removedChecker, sessionFolder, visibleSessions } from '../lib/sessions'
import { when } from '../lib/format'
import { deleteSession, newSession, openJobs, openProjectDialog, renameSession, select, setSessionFolder, toast, toggleSidebar, useAwaitingChats, useChatSessions, useJobOf, useStore } from '../store'
import type { Item, Job, Project, SessionInfo, SessionView } from '../types'
import { Dropdown, MenuDivider, MenuItem } from './Dropdown'
import { Composer } from './Composer'
import { ProjectAvatar } from './ProjectAvatar'
import { ContextWarning } from './ContextWarning'
import { ItemView } from './Items'
import { LimitWaitBar } from './LimitWait'
import { ScheduledChecks } from './ScheduledChecks'
import { SelectionBar } from './SelectionBar'
import { Todos } from './ToolCard'
import { ToolGroup } from './ToolGroup'
import { AgentsStrip } from './Subagents'
import { AwaitingBadge } from './AwaitingBadge'
import { UnreadBadge } from './UnreadBadge'

const PAGE = 60
// ближе этого к низу — считаем, что чат у низа и снова следим за ответом
const BOTTOM_GAP = 4
// дальше этого от низа — показываем кнопку «вниз»
const DOWN_GAP = 120
const UP_KEYS = new Set(['ArrowUp', 'PageUp', 'Home'])

const isEditable = (t: EventTarget | null) =>
  t instanceof HTMLElement && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName))

// жест вверх достанется вложенной прокрутке (вывод команды, код), а не ленте чата
function innerScrollsUp(root: HTMLElement, target: EventTarget | null) {
  for (let n = target instanceof Element ? target : null; n && n !== root; n = n.parentElement) {
    if (n.scrollTop > 0 && n.scrollHeight > n.clientHeight + 1 && /auto|scroll/.test(getComputedStyle(n).overflowY)) return true
  }
  return false
}

const VERBS = ['Думаю', 'Работаю', 'Разбираюсь', 'Колдую', 'Соображаю', 'Вникаю']

/** Ключ вкладки чата: проект целиком или папка чата вне проекта. */
function tabKey(session: Pick<SessionInfo, 'projectId' | 'folder' | 'cwd'>) {
  return session.projectId ? `project:${session.projectId}` : projectKey(sessionFolder(session))
}

function Working({ started, compacting }: { started: number | null; compacting?: boolean }) {
  const [now, setNow] = useState(Date.now())
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [])
  const secs = started ? Math.max(0, Math.floor(now / 1000 - started)) : 0
  const verb = VERBS[Math.floor(secs / 8) % VERBS.length]
  return (
    <div className="flex items-center gap-2 text-sm">
      <span className="spin-star text-accent">✻</span>
      <span className="shimmer font-medium">{compacting ? 'Сжимаю контекст' : verb}…</span>
      <span className="text-xs text-faint">
        {secs} с · <span className="hidden md:inline">Esc — остановить</span>
      </span>
    </div>
  )
}

/** Ход остановлен пользователем или прерван — план, составленный до этого, больше не актуален. */
function isStopMarker(it: Item) {
  if (it.kind === 'result') return it.subtype === 'error_during_execution'
  if (it.kind === 'note') return it.text === 'Прервано пользователем'
  if (it.kind === 'error') return /^(Остановлено пользователем|Ход( Codex)? прерван)/.test(it.text)
  return false
}

function TodoPanel({ items }: { items: Item[] }) {
  const [open, setOpen] = useState(true)
  const todos = useMemo(() => {
    for (let i = items.length - 1; i >= 0; i--) {
      const it = items[i]
      if (isStopMarker(it)) return null
      if (it.kind === 'tool' && it.name === 'TodoWrite') return (it.input.todos || []) as any[]
    }
    return null
  }, [items])
  if (!todos?.length || todos.every((t) => t.status === 'completed')) return null
  const done = todos.filter((t) => t.status === 'completed').length
  return (
    <div className="mx-auto mb-1 layout-content px-3 md:px-6">
      <div className="rounded-xl border border-line bg-surface/80 px-3 py-2 backdrop-blur">
        <button className="flex w-full items-center gap-2 text-xs text-muted" onClick={() => setOpen(!open)}>
          <ListTodo size={14} />
          План · {done}/{todos.length}
          <ChevronDown size={13} className={`ml-auto transition-transform ${open ? '' : '-rotate-90'}`} />
        </button>
        {open && <div className="mt-1.5 max-h-40 overflow-auto"><Todos todos={todos} /></div>}
      </div>
    </div>
  )
}

function Header({ view }: { view: SessionView }) {
  const session = useStore((s) => s.sessions.find((x) => x.id === view.sid))
  const isDraft = useStore((s) => !!s.drafts[view.sid])
  const [menu, setMenu] = useState(false)
  const menuBtn = useRef<HTMLButtonElement>(null)
  const title = session?.title || (isDraft ? 'Новая сессия' : 'Сессия')
  const cwd = sessionFolder(view) ?? (view.folder === undefined ? sessionFolder(session) : null)
  const job = useJobOf(view.sid)

  return (
    <header className="pt-safe flex h-12 shrink-0 items-center gap-2 border-b border-line/60 px-2 md:px-4">
      <button aria-label="Меню" className="rounded-md p-1.5 text-muted hover:bg-surface2 md:hidden" onClick={() => toggleSidebar(true)}>
        <Menu size={19} />
      </button>
      <span className="hidden md:block">{job ? <span className="flex h-[26px] w-[26px] items-center justify-center rounded-[calc(7px*var(--radius-scale,1))] bg-surface2 text-accent"><AlarmClock size={15} /></span> : <ProjectAvatar name={cwd ? folderLabel(cwd) : null} size={26} />}</span>
      <div className="min-w-0 flex-1">
        {/* на мобиле сверху — только проект, чаты переключаются вкладками ниже */}
        <div className="flex min-w-0 items-center gap-1.5 md:hidden">
          {job ? <AlarmClock size={15} className="shrink-0 text-accent" /> : <ProjectAvatar name={cwd ? folderLabel(cwd) : null} size={20} />}
          <span className="truncate text-[15px] font-medium" title={cwd || undefined}>{job ? job.name : folderLabel(cwd)}</span>
          {session?.branch && session.branch !== 'HEAD' && (
            <span className="flex shrink-0 items-center gap-1 text-[11px] text-faint">
              <GitBranch size={11} />
              {session.branch}
            </span>
          )}
        </div>
        <div className="hidden truncate text-[14px] font-medium md:block">{title}</div>
        <div className="meta hidden items-center gap-2.5 md:flex">
          <span className="flex min-w-0 items-center gap-1" title={cwd || undefined}>
            <span className="truncate">{cwd ? `~/${folderLabel(cwd)}` : 'без папки'}</span>
          </span>
          {job && (
            <button onClick={openJobs} title="Открыть задания" className="flex min-w-0 items-center gap-1 text-accent/90 hover:text-accent hover:underline">
              <AlarmClock size={11} className="shrink-0" />
              <span className="truncate">Задание «{job.name}»</span>
            </button>
          )}
          {session?.branch && session.branch !== 'HEAD' && (
            <span className="flex items-center gap-1">
              <GitBranch size={11} />
              {session.branch}
            </span>
          )}
        </div>
      </div>
      {session && (
        <>
          <button ref={menuBtn} className="rounded-md p-1.5 text-muted hover:bg-surface2" onClick={() => setMenu(!menu)}>
            <MoreHorizontal size={18} />
          </button>
          {menu && (
            <Dropdown anchor={menuBtn} onClose={() => setMenu(false)} side="bottom" align="end" width={208} title={title}>
              <MenuItem
                icon={<Pencil size={16} className="text-muted" />}
                label="Переименовать"
                onClick={async () => {
                  setMenu(false)
                  const t = prompt('Название сессии', title)
                  if (t?.trim()) await renameSession(view.sid, t.trim()).catch((e) => toast(e.message))
                }}
              />
              <MenuItem
                icon={<Trash2 size={16} />}
                label="Удалить"
                danger
                onClick={async () => {
                  setMenu(false)
                  if (confirm(view.unified ? 'Удалить чат из Web? Исходные сессии агентов сохранятся.' : view.engine === 'codex' ? 'Удалить сессию Codex из Web? Исходный тред CLI сохранится.' : 'Удалить сессию? История будет удалена и из Claude Code.'))
                    await deleteSession(view.sid).catch((e) => toast(e.message))
                }}
              />
            </Dropdown>
          )}
        </>
      )}
    </header>
  )
}

/** Мобильные вкладки: все чаты текущего проекта + «＋» для нового чата в нём. */
function ProjectTabs({ view, cwd }: { view: SessionView; cwd: string | null }) {
  const sessions = useChatSessions(view.sid)
  const hiddenProjects = useStore((s) => s.hiddenProjects)
  const running = useStore((s) => s.running)
  const awaiting = useAwaitingChats()
  const unread = useStore((s) => s.unread)
  const chatFilter = useStore((s) => s.chatFilter)
  const engine = view.engine || 'claude'
  const account = useStore((s) => s.defaultAccount[engine])
  const bar = useRef<HTMLDivElement>(null)
  const key = view.projectId ? `project:${view.projectId}` : projectKey(cwd)
  const tabs = useMemo(() => {
    const removed = removedChecker(hiddenProjects) // чаты проекта, убранного из списка, — кроме открытого
    return visibleSessions(sessions, chatFilter, engine, account, view.sid)
      .filter((x) => tabKey(x) === key && (x.id === view.sid || !removed(x)))
  }, [sessions, hiddenProjects, key, engine, view.sid, chatFilter, account])

  // При вводе текста или отправке вкладка может переместиться без изменения их количества.
  const activeIndex = tabs.findIndex((tab) => tab.id === view.sid)
  useEffect(() => {
    bar.current?.querySelector<HTMLElement>('[data-active="true"]')?.scrollIntoView({ inline: 'nearest', block: 'nearest' })
  }, [view.sid, tabs.length, activeIndex])

  const create = () => newSession(cwd, view.engine, [], view.projectId ?? null).catch((e) => toast(e.message))
  return (
    <div className="flex shrink-0 items-center gap-1 border-b border-line/60 py-1.5 pl-2 md:hidden">
      <button onClick={create} title={cwd ? 'Новый чат в этом проекте' : 'Новый чат без папки'} className="shrink-0 rounded-md p-1.5 text-accent hover:bg-surface2">
        <Plus size={17} />
      </button>
      <div ref={bar} className="flex min-w-0 flex-1 gap-1 overflow-x-auto pr-2 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
        {tabs.map((t) => {
          const active = t.id === view.sid
          return (
            <button
              key={t.id}
              data-active={active}
              onClick={() => select(t.id)}
              className={`tab-pill max-w-[11rem] ${active ? 'is-active' : ''}`}
            >
              {t.unsent && <Pencil size={12} aria-label="Не отправлено" className="shrink-0 text-faint" />}
              <span className={`truncate ${unread.has(t.id) ? 'font-semibold text-fg' : ''}`}>{t.title}</span>
              <span className="tab-count shrink-0">{ENGINE_NAME[t.engine || 'claude']}</span>
              {running.has(t.id) && <span className="spin-star shrink-0 text-xs text-accent">✻</span>}
              {awaiting.has(t.id) && <AwaitingBadge />}
              {!running.has(t.id) && unread.has(t.id) && <UnreadBadge />}
            </button>
          )
        })}
      </div>
    </div>
  )
}

/** Мобильные вкладки чата запуска: другие запуски того же задания + переход к заданиям. */
function JobTabs({ view, job }: { view: SessionView; job: Job }) {
  const running = useStore((s) => s.running)
  const unread = useStore((s) => s.unread)
  const bar = useRef<HTMLDivElement>(null)
  const runs = job.runs.filter((r) => r.sid)
  const tabs = runs.some((r) => r.sid === view.sid) ? runs : [{ sid: view.sid, at: null }, ...runs]

  useEffect(() => {
    bar.current?.querySelector<HTMLElement>('[data-active="true"]')?.scrollIntoView({ inline: 'nearest', block: 'nearest' })
  }, [view.sid, tabs.length])

  return (
    <div className="flex shrink-0 items-center gap-1 border-b border-line/60 py-1.5 pl-2 md:hidden">
      <button onClick={openJobs} title="Все задания" className="shrink-0 rounded-md p-1.5 text-accent hover:bg-surface2">
        <AlarmClock size={17} />
      </button>
      <div ref={bar} className="flex min-w-0 flex-1 gap-1 overflow-x-auto pr-2 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
        {tabs.map((r) => {
          const sid = r.sid!
          const active = sid === view.sid
          return (
            <button
              key={sid}
              data-active={active}
              onClick={() => select(sid)}
              className={`tab-pill ${active ? 'is-active' : ''}`}
            >
              <span className={unread.has(sid) ? 'font-semibold text-fg' : ''}>{r.at ? when(r.at) : 'Запуск'}</span>
              {running.has(sid) && <span className="spin-star shrink-0 text-xs text-accent">✻</span>}
              {!running.has(sid) && unread.has(sid) && <UnreadBadge />}
            </button>
          )
        })}
      </div>
    </div>
  )
}

function Empty({ view, cwd }: { view: SessionView; cwd: string | null }) {
  const projects = useStore((s) => s.projects)
  const [menu, setMenu] = useState(false)
  const [busy, setBusy] = useState(false)
  const existingBtn = useRef<HTMLButtonElement>(null)
  // Простой чат: без папки и без проекта. У него в центре — выбор, куда его привязать.
  const plain = !cwd && !view.projectId
  const project = view.projectId ? projects.find((item) => item.id === view.projectId) : null
  const visible = projects.filter((item) => !item.hidden && item.folders.length > 0)
  const title = plain ? 'Обычный чат' : project ? `Чат в проекте «${project.name}»` : 'Чат в папке'
  const subtitle = plain ? 'Без проекта и папки. Опишите задачу ниже.' : 'Опишите задачу ниже.'
  const bind = async (item: Project) => {
    const folder = primaryFolder(item)
    if (!folder || busy) return
    setBusy(true)
    try {
      await setSessionFolder(view.sid, folder, item.id)
      setMenu(false)
    } catch (e: any) {
      toast(e?.message || 'Не удалось привязать проект')
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="flex h-full flex-col items-center justify-center px-6 pb-16 text-center">
      <div className="text-3xl leading-none text-accent">✻</div>
      <h2 className="hero-title mt-5 !text-[clamp(26px,3vw,34px)]">{title}<br /><span className="dim">{subtitle}</span></h2>
      {cwd && (
        <div className="mt-4 flex max-w-full items-center gap-2 rounded-full border border-line bg-surface py-1 pr-3 pl-1.5 font-mono text-xs text-muted">
          <ProjectAvatar name={folderLabel(cwd)} size={18} />
          <span className="truncate">{cwd}</span>
        </div>
      )}
      {plain && (
        <div aria-label="Куда привязать сессию" className="mt-8 grid w-full max-w-[460px] gap-2 sm:grid-cols-2">
          <button ref={existingBtn} type="button" aria-label="Сессия в существующем проекте" aria-haspopup="menu" aria-expanded={menu} disabled={busy}
            onClick={() => setMenu(!menu)}
            className="flex min-w-0 items-center gap-3 rounded-xl border border-line bg-surface px-3.5 py-3 text-left hover:border-faint disabled:opacity-50">
            <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-surface2 text-accent"><FolderOpen size={18} /></span>
            <span className="min-w-0">
              <span className="block text-[13px] font-medium">Сессия в существующем проекте</span>
              <span className="meta block">Выбрать проект из списка</span>
            </span>
          </button>
          <button type="button" aria-label="Сессия в новом проекте" disabled={busy}
            onClick={() => openProjectDialog(null, view.sid)}
            className="flex min-w-0 items-center gap-3 rounded-xl border border-line bg-surface px-3.5 py-3 text-left hover:border-faint disabled:opacity-50">
            <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-surface2 text-accent"><FolderPlus size={18} /></span>
            <span className="min-w-0">
              <span className="block text-[13px] font-medium">Сессия в новом проекте</span>
              <span className="meta block">Создать проект и чат в нём</span>
            </span>
          </button>
        </div>
      )}
      {plain && menu && (
        <Dropdown anchor={existingBtn} onClose={() => setMenu(false)} side="top" width={320} title="Сессия в существующем проекте">
          <div className="px-1 py-1">
            {visible.map((item) => (
              <MenuItem key={item.id} disabled={busy || !primaryFolder(item)}
                icon={<ProjectAvatar name={item.name} size={18} />}
                label={item.name} hint={item.folders.map((folder) => folder.path).join(' · ')}
                onClick={() => void bind(item)} />
            ))}
            {visible.length === 0 && <div className="px-3 py-3 text-sm text-faint">Проектов пока нет</div>}
            <MenuDivider />
            <MenuItem icon={<Plus size={16} className="text-muted" />} label="Новый проект…"
              onClick={() => { setMenu(false); openProjectDialog(null, view.sid) }} />
          </div>
        </Dropdown>
      )}
    </div>
  )
}

export function Chat({ view }: { view: SessionView }) {
  const scroller = useRef<HTMLDivElement>(null)
  // true — держим ленту у низа, пока агент пишет. Любой жест вверх снимает это,
  // и лента стоит там, где её оставили, пока сами не вернутся к низу
  const stick = useRef(true)
  const lastTop = useRef(0)
  const scrollEnd = useRef(0)
  const [showDown, setShowDown] = useState(false)
  const session = useStore((s) => s.sessions.find((x) => x.id === view.sid))
  const cwd = view.cwd || session?.cwd || null
  const folder = sessionFolder(view) ?? (view.folder === undefined ? sessionFolder(session) : null)
  const job = useJobOf(view.sid)
  const place = useMemo(() => ({ sid: view.sid, cwd }), [view.sid, cwd])

  const waiting = useMemo(() => {
    const s = new Set<string>()
    for (const it of view.items) if (it.kind === 'permission' && it.state === 'pending' && it.tool_use_id) s.add(it.tool_use_id)
    return s
  }, [view.items])

  // Показываем хвост длинной сессии, ранние элементы — по кнопке. Начало окна стоит на месте,
  // пока идёт ответ: если бы новые элементы снизу выталкивали старые сверху, лента под
  // читающим выше сдвигалась бы на каждом новом элементе
  const [from, setFrom] = useState<number | null>(null)
  useLayoutEffect(() => {
    stick.current = true
    lastTop.current = 0
    scrollEnd.current = 0
    setShowDown(false)
    setFrom(null)
  }, [view.sid])
  const entries = useMemo(() => groupChatItems(view.items, view.engine), [view.items, view.engine])
  const tail = Math.max(0, entries.length - PAGE)
  const hidden = from === null ? tail : Math.min(from, tail)
  const visible = hidden ? entries.slice(hidden) : entries
  useLayoutEffect(() => {
    if (!view.loaded || !entries.length) return
    // окно разрослось, а лента у низа: лишнее сверху срезаем пачкой — у низа этого не видно.
    // from > tail — ленту перезагрузили короче, начинаем окно заново
    if (from === null || from > tail || (stick.current && entries.length - from > PAGE * 2)) setFrom(tail)
  }, [view.loaded, entries.length, from, tail])

  // «прилипание» к низу: следим за ростом содержимого и за размером самой ленты
  // (растёт поле ввода, открывается клавиатура), а не крутим на каждой перерисовке
  const content = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const el = scroller.current
    const box = content.current
    if (!el || !box) return
    const onResize = () => {
      scrollEnd.current = Math.max(0, el.scrollHeight - el.clientHeight)
      // пока в ленте выделяют текст, не уводим его из-под пальца; снимут выделение — догоним низ
      const selecting = !!selectedText(el)
      if (stick.current && !selecting) {
        if (el.scrollTop < scrollEnd.current - 2) el.scrollTop = scrollEnd.current
        lastTop.current = el.scrollTop
      }
      setShowDown((!stick.current || selecting) && scrollEnd.current - el.scrollTop > DOWN_GAP)
    }
    let wasSelecting = false
    const onSelection = () => {
      const selecting = !!selectedText(el)
      if (wasSelecting && !selecting) onResize()
      wasSelecting = selecting
    }
    document.addEventListener('selectionchange', onSelection)
    onResize()
    const ro = new ResizeObserver(onResize)
    ro.observe(box)
    ro.observe(el)
    return () => {
      ro.disconnect()
      document.removeEventListener('selectionchange', onSelection)
    }
  }, [view.sid, view.loaded, visible.length === 0])

  // Жест вверх отпускает низ сразу, ещё до события scroll. Иначе новый текст агента
  // успевает вернуть ленту вниз посреди прокрутки — она дёргается или не уходит вверх
  const upAt = useRef(-Infinity)
  const held = useRef(false)
  useEffect(() => {
    const el = scroller.current
    if (!el) return
    const release = (target: EventTarget | null) => {
      upAt.current = performance.now()
      if (el.scrollTop > 0 && !innerScrollsUp(el, target)) stick.current = false
    }
    let touchY = 0
    const onWheel = (e: WheelEvent) => {
      if (!e.ctrlKey && e.deltaY < 0 && Math.abs(e.deltaY) >= Math.abs(e.deltaX)) release(e.target)
    }
    const onTouchStart = (e: TouchEvent) => {
      touchY = e.touches[0]?.clientY ?? 0
    }
    const onTouchMove = (e: TouchEvent) => {
      if (e.touches.length !== 1) return
      const y = e.touches[0].clientY
      if (y - touchY > 6) release(e.target) // палец идёт вниз — лента едет вверх
      touchY = Math.min(touchY, y)
    }
    const onKey = (e: KeyboardEvent) => {
      if ((UP_KEYS.has(e.key) || (e.key === ' ' && e.shiftKey)) && !isEditable(e.target)) release(null)
    }
    // кнопка мыши зажата в ленте: тянут ползунок или выделяют текст за край
    const onDown = () => { held.current = true }
    const onUp = () => { held.current = false }
    el.addEventListener('wheel', onWheel, { passive: true })
    el.addEventListener('touchstart', onTouchStart, { passive: true })
    el.addEventListener('touchmove', onTouchMove, { passive: true })
    el.addEventListener('keydown', onKey)
    el.addEventListener('pointerdown', onDown)
    window.addEventListener('pointerup', onUp)
    window.addEventListener('pointercancel', onUp)
    return () => {
      el.removeEventListener('wheel', onWheel)
      el.removeEventListener('touchstart', onTouchStart)
      el.removeEventListener('touchmove', onTouchMove)
      el.removeEventListener('keydown', onKey)
      el.removeEventListener('pointerdown', onDown)
      window.removeEventListener('pointerup', onUp)
      window.removeEventListener('pointercancel', onUp)
    }
  }, [])

  // Дошли до самого низа — снова следим за ответом. Лента поехала вверх во время
  // жеста пользователя (ползунок, жест, который не поймали выше) — отпускаем низ.
  // Без жеста сдвиг вверх — это браузер подстроил позицию (scroll anchoring) под
  // изменившиеся элементы выше экрана; низ из-за этого не отпускаем
  const onScroll = () => {
    const el = scroller.current
    if (!el) return
    const top = el.scrollTop
    const gap = scrollEnd.current - top
    const byUser = held.current || performance.now() - upAt.current < 1000
    if (gap < BOTTOM_GAP) stick.current = true
    else if (byUser && top < lastTop.current - 1) stick.current = false
    lastTop.current = top
    setShowDown(!stick.current && gap > DOWN_GAP)
  }

  // своё отправленное сообщение возвращает к низу, даже если до этого читали выше
  const last = view.items[view.items.length - 1]
  const sentId = last?.kind === 'user' && last.pending ? last.id : null
  useLayoutEffect(() => {
    const el = scroller.current
    if (!sentId || !el) return
    if (selectedText(el)) document.getSelection()?.removeAllRanges()
    stick.current = true
    el.scrollTop = el.scrollHeight
    lastTop.current = el.scrollTop
    setShowDown(false)
  }, [sentId])

  // подгрузка ранних элементов без прыжка позиции
  const showEarlier = () => {
    const el = scroller.current
    const before = el ? el.scrollHeight - el.scrollTop : 0
    stick.current = false
    setFrom(Math.max(0, hidden - PAGE * 2))
    requestAnimationFrame(() => {
      if (el) el.scrollTop = el.scrollHeight - before
    })
  }

  return (
    <div className="flex h-full min-w-0 flex-1 flex-col">
      <Header view={view} />
      {job ? <JobTabs view={view} job={job} /> : <ProjectTabs view={view} cwd={folder} />}
      <ChatContext value={place}>
      <div ref={scroller} onScroll={onScroll} className="chat-scroll relative min-h-0 flex-1 overflow-y-auto overscroll-contain [-webkit-overflow-scrolling:touch]">
        {!view.loaded ? (
          <div className="flex h-full items-center justify-center text-sm text-faint">Загрузка…</div>
        ) : view.items.length === 0 ? (
          <Empty view={view} cwd={folder} />
        ) : (
          <div ref={content} className="mx-auto layout-content space-y-4 px-4 pt-6 pb-8 md:px-6">
            {hidden > 0 && (
              <button onClick={showEarlier} className="mx-auto block rounded-full border border-line px-4 py-1.5 text-xs text-muted hover:bg-surface2 hover:text-fg">
                Показать ранние ({hidden})
              </button>
            )}
            {visible.map((item, i) => (
              <div key={`${view.sid}:${item.id}`}>
                {(item.kind === 'text' || item.kind === 'user') && item.scheduled && (
                  <div className={`mb-1 flex items-center gap-1.5 text-xs text-muted ${item.kind === 'user' ? 'justify-end' : ''}`}>
                    <Clock size={13} aria-hidden="true" />
                    {item.kind === 'user' ? 'Отправлено запланированной задачей' : 'Запланированная задача'}
                    {item.kind === 'text' && item.timestamp && ` · ${when(item.timestamp / 1000)}`}
                  </div>
                )}
                {item.kind === 'text' && item.engine && (
                  <div className="meta mb-1.5 flex items-center gap-1.5"><span className="h-1.5 w-1.5 rounded-full bg-accent" />{item.engine === 'api' ? item.model || 'API-провайдер' : `${item.engine === 'codex' ? 'Codex' : 'Claude'}${item.model ? ` · ${item.model}` : ''}`}</div>
                )}
                {item.kind === 'user' && item.engine && (
                  <div className="mb-1 text-right text-[11px] text-faint">Для {item.engine === 'codex' ? 'Codex' : item.engine === 'api' ? 'API-провайдера' : 'Claude'}{item.cancelled ? ' · отменено' : ''}</div>
                )}
                {item.kind === 'checks'
                  ? <ScheduledChecks runs={item.runs} sid={view.sid} cwd={cwd} waiting={waiting} />
                  : item.kind === 'tools'
                  ? <ToolGroup items={item.items} cwd={cwd} waiting={waiting} running={view.state.running} />
                  : <ItemView item={item} sid={view.sid} cwd={cwd} waiting={waiting}
                      final={i + 1 < visible.length ? visible[i + 1].kind === 'result' || visible[i + 1].kind === 'user' : !view.state.running} />}
              </div>
            ))}
            {view.state.running && <Working started={view.state.started} compacting={view.state.compacting} />}
          </div>
        )}
      </div>
      </ChatContext>
      <div className="pointer-events-none relative z-10">
        <div className="absolute bottom-3 left-1/2 flex -translate-x-1/2 items-center gap-2">
          {showDown && (
            <button
              type="button"
              className="pointer-events-auto rounded-full border border-line bg-surface p-2 text-muted shadow-lg hover:text-fg pointer-coarse:p-2.5"
              aria-label="К последнему сообщению"
              title="К последнему сообщению"
              onClick={() => {
                stick.current = true
                const el = scroller.current
                if (selectedText(el)) document.getSelection()?.removeAllRanges()
                if (el) el.scrollTop = el.scrollHeight
              }}
            >
              <ChevronDown size={16} />
            </button>
          )}
          <SelectionBar key={view.sid} feed={scroller} sid={view.sid} />
        </div>
      </div>
      <AgentsStrip sid={view.sid} />
      <TodoPanel items={view.items} />
      <LimitWaitBar view={view} />
      <ContextWarning view={view} cwd={cwd} />
      <Composer key={view.sid} view={view} />
    </div>
  )
}
