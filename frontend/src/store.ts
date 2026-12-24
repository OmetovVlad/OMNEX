import { useMemo } from 'react'
import { create } from 'zustand'
import { api, ApiError, getToken, setToken } from './api'
import { focusAgent, handleAgentsMessage } from './agents'
import { ATTACH_MARK, fileSize, saveSessionFiles, type Uploaded } from './lib/files'
import { draftTitle, loadDrafts, saveDrafts, type Draft } from './lib/drafts'
import type { Attachment } from './lib/images'
import { haptic, tg } from './lib/telegram'
import { closeWindow, openWindow } from './lib/windows'
import { applyUpdateStatus } from './update'
import { chatSessions, folderLabel, jobKey, projectKey, removedChecker, sessionFolder } from './lib/sessions'
import type { AccountIds, AccountInfo, AccountLogin, AccountsState, AgentEngine, Caps, Engine, HiddenProject, Item, Job, LimitWait, Meta, OfficeAgent, OfficeEvent, Prefs, Project, RunState, SessionInfo, SessionView } from './types'
import { applyServerPrefs } from './lib/synced'
import { handleScenariosMessage, loadScenarios, parseScenarioHash, routeHash, setScenarioRoute } from './scenarios/store'
import type { ScenarioRoute } from './scenarios/types'

type Conn = 'connecting' | 'online' | 'offline'
export type Toast = { text: string; action?: { label: string; run: () => void } }
export type WorkspaceTool = 'browser' | 'files' | 'git' | 'services' | 'office' | 'agents' | 'terminal' | 'argus' | `addon:${string}`

type Store = {
  auth: 'unknown' | 'in' | 'out'
  totp: boolean
  conn: Conn
  meta: Meta | null
  projects: Project[]
  hiddenProjects: HiddenProject[] // убранные из левой панели
  sessions: SessionInfo[]
  running: Set<string>
  unread: Set<string>
  current: string | null
  views: Record<string, SessionView>
  drafts: Record<string, Draft> // новые чаты до их появления в списке сервера
  toast: Toast | null
  sidebar: boolean
  page: 'chat' | 'jobs' | 'skills' | 'agents' | 'office' | 'scenarios'
  office: { agents: Record<string, OfficeAgent>; feed: OfficeEvent[]; loaded: boolean }
  activeTool: WorkspaceTool | null
  fileRequest: { path: string } | null
  browserRequest: { url: string; id: number } | null // открыть адрес во встроенном браузере
  jobs: Job[] // задания Claude и Codex вместе
  jobsLoaded: boolean
  lightbox: { images: LightboxImage[]; index: number } | null
  limits: Record<string, unknown>
  limitResets: Record<string, unknown> // аккаунт Claude → неиспользованные сбросы лимитов
  limitWaits: Record<string, LimitWait> // чат → когда он сам продолжится после лимита
  codexLimitRevision: Record<string, number>
  accounts: AccountInfo[]
  defaultAccount: AccountIds
  accountLogins: Record<string, AccountLogin>
  accountsOpen: boolean
  providersOpen: boolean
  chatFilter: 'all' | 'profile'
  engine: Engine // движок для новых чатов
}

const IDLE: RunState = { running: false, queued: 0, model: null, started: null }

// Запоминаем и незавершённые ответы: они могли закончиться, пока страница была закрыта.
const ACTIVITY_KEY = 'chatActivity:v1'
function savedActivity(): { running: Set<string>; unread: Set<string> } {
  try {
    const data = JSON.parse(localStorage.getItem(ACTIVITY_KEY) || '{}')
    const ids = (value: unknown) => new Set<string>(Array.isArray(value) ? value.filter((id) => typeof id === 'string') : [])
    return { running: ids(data.running), unread: ids(data.unread) }
  } catch {
    return { running: new Set(), unread: new Set() }
  }
}

export const useStore = create<Store>(() => ({
  auth: 'unknown',
  totp: false,
  conn: 'offline',
  meta: null,
  projects: [],
  hiddenProjects: [],
  sessions: [],
  ...savedActivity(),
  current: null,
  views: {},
  drafts: loadDrafts(),
  toast: null,
  sidebar: false,
  page: 'chat',
  office: { agents: {}, feed: [], loaded: false },
  activeTool: null,
  fileRequest: null,
  browserRequest: null,
  jobs: [],
  jobsLoaded: false,
  lightbox: null,
  limits: {},
  limitResets: {},
  limitWaits: {},
  codexLimitRevision: {},
  accounts: [],
  defaultAccount: { claude: null, codex: null },
  accountLogins: {},
  accountsOpen: false,
  providersOpen: false,
  chatFilter: localStorage.getItem('chatFilter') === 'profile' ? 'profile' : 'all',
  engine: localStorage.getItem('engine') === 'codex' ? 'codex' : 'claude',
}))

const set = useStore.setState
const get = useStore.getState

// черновики новых сессий переживают перезагрузку страницы
useStore.subscribe((s, prev) => {
  if (s.drafts !== prev.drafts) saveDrafts(s.drafts)
  if (s.unread !== prev.unread || s.running !== prev.running) {
    try {
      localStorage.setItem(ACTIVITY_KEY, JSON.stringify({ running: [...s.running], unread: [...s.unread] }))
    } catch { /* При недоступном хранилище отметки работают до закрытия страницы. */ }
  }
})

function isReading(sid: string) {
  const s = get()
  return s.auth === 'in' && s.conn === 'online' && s.page === 'chat' && s.current === sid
    && s.views[sid]?.loaded && document.visibilityState === 'visible' && document.hasFocus()
}

function markCurrentRead() {
  const { current, unread } = get()
  if (!current || !unread.has(current) || !isReading(current)) return
  const next = new Set(unread)
  next.delete(current)
  set({ unread: next })
}

window.addEventListener('focus', markCurrentRead)

export function setLimitResets(account: string, resets: unknown) {
  set((s) => ({ limitResets: { ...s.limitResets, [account]: resets } }))
}

let toastTimer: number | undefined
/** Короткое сообщение сверху; с действием (например, «Вернуть») держится дольше. */
export function toast(text: string, action?: Toast['action']) {
  set({ toast: { text, action } })
  clearTimeout(toastTimer)
  toastTimer = window.setTimeout(() => set({ toast: null }), action ? 8000 : 4000)
}

export function closeToast() {
  clearTimeout(toastTimer)
  set({ toast: null })
}

// ---------- вход ----------
export async function checkAuth() {
  if (tg) {
    // Mini App: входим подписанными данными Telegram, без пароля
    try {
      const { token } = await api<{ token: string }>('/api/auth/telegram', { method: 'POST', json: { init_data: tg.initData } })
      setToken(token)
      set({ auth: 'in' })
      start()
      return
    } catch (e: any) {
      setToken(null)
      toast(e.message || 'Не удалось войти через Telegram')
    }
  }
  try {
    const me = await api<{ authenticated: boolean; totp: boolean }>('/api/auth/me')
    set({ auth: me.authenticated ? 'in' : 'out', totp: me.totp })
    if (me.authenticated) start()
  } catch {
    set({ auth: 'out' })
    toast('Сервер на ПК недоступен')
  }
}

export async function login(username: string, password: string, code: string) {
  await api('/api/auth/login', { method: 'POST', json: { username, password, code } })
  set({ auth: 'in' })
  start()
}

export async function logout() {
  await api('/api/auth/logout', { method: 'POST' }).catch(() => {})
  setToken(null)
  socket?.close()
  socket = null
  set({ auth: 'out', meta: null, views: {}, sessions: [], current: null, accountsOpen: false, accountLogins: {} })
}

function onAuthLost() {
  setToken(null)
  socket?.close()
  socket = null
  set({ auth: 'out', meta: null, accountsOpen: false, accountLogins: {} })
}

// ---------- данные ----------
async function start() {
  connect()
  refreshAccounts().catch((e) => {
    if (e instanceof ApiError && e.status === 401) onAuthLost()
  })
  // Отдельно от остального: без этого списка панель просто показывает все проекты.
  api<HiddenProject[]>('/api/projects/hidden').then((hiddenProjects) => set({ hiddenProjects })).catch(() => {})
  try {
    const [meta, projects] = await Promise.all([
      api<Meta>('/api/meta'), api<Project[]>('/api/projects'),
    ])
    set({ meta, projects })
  } catch (e) {
    if (e instanceof ApiError && e.status === 401) onAuthLost()
  }
  void loadScenarios()
  await Promise.all([refreshSessions(), loadJobs()])
  selectFromHash()
}

let sessionsRequest = 0
export async function refreshSessions() {
  const request = ++sessionsRequest
  try {
    const sessions = await api<SessionInfo[]>('/api/sessions')
    if (request !== sessionsRequest) return
    // Заменяем локальные записи серверными за один шаг. В поле ввода уже может быть следующий текст.
    const drafts = { ...get().drafts }
    for (const session of sessions) delete drafts[session.id]
    set({ sessions, drafts })
  } catch (e) {
    if (e instanceof ApiError && e.status === 401) onAuthLost()
  }
}

// ---------- WebSocket ----------
let socket: WebSocket | null = null
let retry = 0
let pingTimer: number | undefined

function connect() {
  if (socket) return
  set({ conn: 'connecting' })
  const proto = location.protocol === 'https:' ? 'wss' : 'ws'
  const ws = new WebSocket(`${proto}://${location.host}/api/ws`)
  socket = ws
  ws.onopen = () => {
    const token = getToken()
    if (token) ws.send(JSON.stringify({ op: 'auth', token }))
    retry = 0
    set({ conn: 'online' })
    const sid = get().current
    if (sid) subscribe(sid)
    clearInterval(pingTimer)
    pingTimer = window.setInterval(() => send({ op: 'ping' }), 25000)
  }
  ws.onmessage = (e) => handle(JSON.parse(e.data))
  ws.onclose = (e) => {
    if (socket !== ws) return
    socket = null
    clearInterval(pingTimer)
    set({ conn: 'offline' })
    if (e.code === 4401) return onAuthLost()
    if (get().auth !== 'in') return
    const delay = Math.min(15000, 500 * 2 ** retry++)
    window.setTimeout(connect, delay)
  }
}

document.addEventListener('visibilitychange', () => {
  // мобильные браузеры рвут сокет в фоне — при возврате переподключаемся сразу
  if (document.visibilityState === 'visible' && !socket && get().auth === 'in') {
    retry = 0
    connect()
  }
  markCurrentRead()
})

function send(msg: Record<string, unknown>): boolean {
  if (socket?.readyState !== WebSocket.OPEN) return false
  socket.send(JSON.stringify(msg))
  return true
}

function subscribe(sid: string) {
  send({ op: 'subscribe', sid, cwd: get().drafts[sid]?.cwd })
}

function patchView(sid: string, fn: (v: SessionView) => Partial<SessionView>) {
  const v = get().views[sid]
  if (!v) return
  set({ views: { ...get().views, [sid]: { ...v, ...fn(v) } } })
}

function applyEvent(items: Item[], ev: any): Item[] {
  switch (ev.op) {
    case 'add': {
      // своё сообщение уже показано заранее (pending) — заменяем его настоящим
      if (ev.item.kind === 'user') {
        const i = items.findIndex((x) => x.kind === 'user' && x.pending)
        if (i >= 0) return items.map((x, j) => (j === i ? ev.item : x))
      }
      return [...items, ev.item]
    }
    case 'patch':
      return items.map((x) => (x.id === ev.id ? ({ ...x, ...ev.set } as Item) : x))
    case 'delta':
      return items.map((x) => (x.id === ev.id && 'text' in x ? ({ ...x, text: x.text + ev.text } as Item) : x))
    default:
      return items
  }
}

let pendingEvents: any[] = []
let flushScheduled = false

function flushEvents() {
  flushScheduled = false
  const batch = pendingEvents
  pendingEvents = []
  const views = { ...get().views }
  const resync = new Set<string>()
  for (const m of batch) {
    const v = views[m.sid]
    if (!v || resync.has(m.sid)) continue
    if (m.seq !== v.seq + 1) {
      resync.add(m.sid) // пропустили событие — берём свежий снимок
      continue
    }
    if (m.ev.op === 'state') {
      const { op: _op, ...state } = m.ev
      if (state.context !== v.state.context) delete capsCache[`${m.sid}:${v.engine || 'claude'}`]
      views[m.sid] = { ...v, seq: m.seq, state }
    } else {
      views[m.sid] = { ...v, seq: m.seq, items: applyEvent(v.items, m.ev) }
    }
  }
  set({ views })
  resync.forEach((sid) => subscribe(sid))
}

function handle(m: any) {
  // снимок должен лечь после уже накопленных событий, иначе они применятся поверх него
  if (m.type === 'snapshot' && pendingEvents.length) flushEvents()
  switch (m.type) {
    case 'hello': {
      const running = new Set<string>(m.running)
      const unread = new Set(get().unread)
      for (const sid of get().running) if (!running.has(sid)) unread.add(sid)
      set({ running, unread, limits: m.limits ?? {}, limitWaits: m.limitWaits ?? {} })
      if (m.accounts && m.defaultAccount) applyAccounts(m)
      if (m.accountLogins) set({ accountLogins: Object.fromEntries(m.accountLogins.map((login: AccountLogin) => [login.id, login])) })
      if (Array.isArray(m.hiddenProjects)) set({ hiddenProjects: m.hiddenProjects })
      if (m.uiPrefs && typeof m.uiPrefs === 'object') applyServerPrefs(m.uiPrefs, true)
      loadOffice()  // после переподключения могли пропустить события офиса
      void loadScenarios()
      break
    }
    case 'update': {
      const news = applyUpdateStatus(m)
      if (news) toast(news)
      break
    }
    case 'models_changed':
      api<Meta>('/api/meta').then((meta) => set({ meta })).catch(() => toast('Не удалось получить новый список моделей'))
      break
    case 'ui_prefs':
      if (m.values && typeof m.values === 'object') applyServerPrefs(m.values, false, m.origin)
      break
    case 'hidden_projects':
      set({ hiddenProjects: m.items })
      break
    case 'snapshot': {
      const pending = (get().views[m.sid]?.items || []).filter((x) => x.kind === 'user' && x.pending)
      set({
        views: {
          ...get().views,
          [m.sid]: { sid: m.sid, cwd: m.cwd, folder: m.folder, items: [...m.items, ...pending], seq: m.seq, state: m.state, prefs: m.prefs, loaded: true, engine: m.engine, unified: m.unified, accounts: m.accounts ?? get().views[m.sid]?.accounts },
        },
      })
      const { current, drafts, sessions } = get()
      const draft = drafts[m.sid]
      // Ссылка на пустой чат может открыться и в другой вкладке, где ещё нет черновика.
      if (m.cwd && (draft || (m.unified && !m.items.length && m.sid === current && !sessions.some((s) => s.id === m.sid)))) {
        const info = { cwd: m.cwd, folder: m.folder, engine: m.engine, accounts: m.accounts }
        const previous = draft ?? { title: '', updated: Date.now() }
        set({ drafts: { ...drafts, [m.sid]: { ...previous, ...info } } })
      }
      if (m.sid === get().current && m.engine && m.engine !== 'api') {
        localStorage.setItem('engine', m.engine)
        set({ engine: m.engine })
      }
      if (m.sid === get().current) markCurrentRead()
      break
    }
    case 'event':
      // события потока копим и применяем пачкой раз в кадр — иначе на каждый кусочек текста
      // перерисовывался бы весь чат и прокрутка дёргалась
      pendingEvents.push(m)
      if (!flushScheduled) {
        flushScheduled = true
        requestAnimationFrame(flushEvents)
      }
      break
    case 'status': {
      const running = new Set(get().running)
      const unread = new Set(get().unread)
      if (!m.running && running.has(m.sid)) {
        if (isReading(m.sid)) unread.delete(m.sid)
        else unread.add(m.sid)
      }
      if (m.running) running.add(m.sid)
      else running.delete(m.sid)
      set({ running, unread })
      if (get().page === 'jobs' || jobRunSids().has(m.sid)) loadJobs()
      if (!m.running) {
        haptic('success')
        if (m.sid !== get().current) notify(`${get().views[m.sid]?.engine === 'codex' ? 'Codex' : 'Claude'} закончил`, titleOf(m.sid))
      }
      break
    }
    case 'attention':
      haptic('warning')
      notify('Нужно разрешение', `${m.tool} · ${titleOf(m.sid)}`)
      break
    case 'prefs':
      patchView(m.sid, () => ({ prefs: m.prefs }))
      break
    case 'sessions_changed':
      void refreshSessions()
      break
    case 'limits':
      if (m.engine === 'codex') {
        set((s) => ({ codexLimitRevision: { ...s.codexLimitRevision, [m.id]: (s.codexLimitRevision[m.id] || 0) + 1 } }))
      } else if (m.id) {
        set((s) => ({ limits: { ...s.limits, [m.id]: m.limits } }))
      }
      break
    case 'limit_wait': {
      const limitWaits = { ...get().limitWaits }
      if (m.wait) limitWaits[m.sid] = m.wait
      else delete limitWaits[m.sid]
      set({ limitWaits })
      break
    }
    case 'limit_resets':
      setLimitResets(m.id, m.resets)
      break
    case 'accounts':
      applyAccounts(m)
      break
    case 'account_login':
      saveAccountLogin(m)
      break
    case 'session_accounts':
      applySessionAccounts(m.sid, m.accounts)
      break
    case 'jobs_changed':
      loadJobs()
      break
    case 'scenarios_changed':
    case 'scenario_run':
      handleScenariosMessage(m)
      break
    case 'activity':
      applyActivity(m.agent, m.events)
      break
    case 'agents':
    case 'agent_item':
      handleAgentsMessage(m)
      break
    case 'error':
      toast(m.text)
      break
  }
}

function titleOf(sid: string) {
  return get().sessions.find((s) => s.id === sid)?.title || 'Сессия'
}

function notify(title: string, body: string) {
  if (document.visibilityState === 'visible' && document.hasFocus()) return
  if ('Notification' in window && Notification.permission === 'granted') {
    new Notification(title, { body, icon: '/apple-touch-icon.png' })
  }
}

// ---------- черновики новых чатов ----------
/** До первого сообщения показываем начало набранного текста. После отправки сохраняем
 * заголовок до обновления списка, даже если поле ввода уже очищено. */
export function noteUnsent(sid: string, text: string, files: boolean) {
  const draft = get().drafts[sid]
  if (!draft || draft.sent) return
  const title = draftTitle(text, files)
  if (draft.title !== title) patchDraft(sid, { title, updated: Date.now() })
}

function patchDraft(sid: string, patch: Partial<Draft>) {
  const { drafts } = get()
  if (drafts[sid]) set({ drafts: { ...drafts, [sid]: { ...drafts[sid], ...patch } } })
}

function isEmptyDraft(sid: string) {
  const { drafts, views, running } = get()
  const draft = drafts[sid]
  const view = views[sid]
  return draft && !draft.title && !draft.sent && !running.has(sid)
    && !view?.items.length && !view?.state.running && !view?.state.queued
}

function leaveChat() {
  const { current, drafts, views } = get()
  if (!current) return
  send({ op: 'unsubscribe', sid: current })
  if (!isEmptyDraft(current)) return
  const next = { ...drafts }
  const remaining = { ...views }
  delete next[current]
  delete remaining[current]
  set({ drafts: next, views: remaining })
}

// ---------- действия ----------
export function select(sid: string | null) {
  const prev = get().current
  if (prev) focusAgent(prev, null)
  if (prev !== sid) leaveChat()
  const session = sid ? get().drafts[sid] || get().sessions.find((s) => s.id === sid) : undefined
  const engine = sid ? get().views[sid]?.engine || session?.engine : null
  const cli = engine && engine !== 'api' ? engine : null // API-чат не меняет движок для новых чатов
  if (cli) localStorage.setItem('engine', cli)
  set({ current: sid, sidebar: false, page: 'chat', ...(cli ? { engine: cli } : {}) })
  if (sid) {
    if (!get().views[sid]) {
      set({
        views: {
          ...get().views,
          [sid]: { sid, cwd: session?.cwd ?? null, folder: sessionFolder(session), accounts: session?.accounts, items: [], seq: 0, state: IDLE, prefs: { model: null, mode: 'default', effort: null }, loaded: false, engine: engine || get().engine },
        },
      })
    }
    subscribe(sid)
  }
  const hash = sid ? `#/s/${sid}` : '#/'
  if (location.hash !== hash) history.replaceState(null, '', hash)
}

export function selectFromHash() {
  // ?s=<id> — ссылка из уведомления Telegram (хеш там занят данными Mini App)
  const q = new URLSearchParams(location.search).get('s')
  if (q) {
    history.replaceState(null, '', location.pathname + `#/s/${q}`)
    return select(q)
  }
  const scenarioRoute = parseScenarioHash(location.hash)
  if (scenarioRoute) return openScenarios(scenarioRoute)
  if (location.hash.startsWith('#/jobs')) return openJobs()
  if (location.hash.startsWith('#/skills')) return openSkills()
  if (location.hash.startsWith('#/agents')) return openAgents()
  if (location.hash.startsWith('#/office')) return openOffice()
  if (location.hash.startsWith('#/files')) return openFiles()
  const m = location.hash.match(/^#\/s\/([\w-]+)/)
  if (m && m[1] !== get().current) select(m[1])
}

export function openSkills() {
  openLibrary('skills')
}

/** Раздел «Агенты»: свои субагенты Claude и роли Codex. */
export function openAgents() {
  openLibrary('agents')
}

function openLibrary(page: 'skills' | 'agents') {
  leaveChat()
  set({ page, current: null, sidebar: false })
  if (location.hash !== `#/${page}`) history.replaceState(null, '', `#/${page}`)
}

export function openFiles(path?: string) {
  set({ activeTool: 'files', fileRequest: path ? { path } : null, sidebar: false })
}

export function closeTool() {
  const { current, activeTool } = get()
  if (current && activeTool === 'agents') focusAgent(current, null)
  set({ activeTool: null, fileRequest: null })
  if (location.hash.startsWith('#/files')) {
    const { current, page } = get()
    history.replaceState(null, '', current ? `#/s/${current}` : page === 'chat' ? '#/' : `#/${page}`)
  }
}

export function toggleTool(tool: WorkspaceTool) {
  if (get().activeTool === tool) closeTool()
  else set({ activeTool: tool, fileRequest: null, sidebar: false })
}

export function openSessionAgent(sid: string, id: string) {
  if (get().current !== sid) select(sid)
  focusAgent(sid, id)
  set({ activeTool: 'agents', fileRequest: null, sidebar: false })
}

/** Открыть адрес в новой вкладке встроенного браузера: он работает на ПК и видит его localhost. */
export function openInBrowser(url: string) {
  set({ activeTool: 'browser', browserRequest: { url, id: Date.now() }, fileRequest: null, sidebar: false })
}

export function takeBrowserRequest(id: number) {
  if (get().browserRequest?.id === id) set({ browserRequest: null })
}

/** Папка, в которой работает открытый чат: явная папка проекта или исходная cwd старых сессий. */
export function useChatFolder() {
  return useStore((s) => {
    const sid = s.page === 'chat' ? s.current : null
    if (!sid) return null
    const view = s.views[sid]
    return (view ? sessionFolder(view) : sessionFolder(s.sessions.find((x) => x.id === sid))) || null
  })
}

// ---------- офис агентов ----------
const OFFICE_FEED = 80

function applyActivity(agent: OfficeAgent, events: OfficeEvent[] = []) {
  set((s) => {
    // События, отправленные сразу после снимка, могут уже быть в нём
    const last = s.office.feed.length ? s.office.feed[s.office.feed.length - 1].id : 0
    const fresh = events.filter((e) => e.id > last)
    return {
      office: {
        ...s.office,
        agents: { ...s.office.agents, [agent.sid]: agent },
        feed: fresh.length ? [...s.office.feed, ...fresh].slice(-OFFICE_FEED) : s.office.feed,
      },
    }
  })
}

let officeRequest = 0
export async function loadOffice() {
  const request = ++officeRequest
  try {
    const data = await api<{ agents: OfficeAgent[]; feed: OfficeEvent[] }>('/api/activity')
    if (request !== officeRequest) return
    set({ office: { agents: Object.fromEntries(data.agents.map((a) => [a.sid, a])), feed: data.feed.slice(-OFFICE_FEED), loaded: true } })
  } catch {
    if (request === officeRequest) set((s) => ({ office: { ...s.office, loaded: true } }))
  }
}

export function openOffice() {
  leaveChat()
  set({ page: 'office', current: null, sidebar: false })
  if (location.hash !== '#/office') history.replaceState(null, '', '#/office')
  loadOffice()
}

/** Раздел «Сценарии»: список, прогон или редактор сценария. */
export function openScenarios(route: ScenarioRoute = { view: 'list' }) {
  leaveChat()
  set({ page: 'scenarios', current: null, sidebar: false })
  const hash = routeHash(route)
  if (location.hash !== hash) history.replaceState(null, '', hash)
  setScenarioRoute(route)
}

export function openJobs() {
  leaveChat()
  set({ page: 'jobs', current: null, sidebar: false })
  if (location.hash !== '#/jobs') history.replaceState(null, '', '#/jobs')
  loadJobs()
}

type JobsResponse = { engine?: Engine; tasks: Job[] }
let jobsRequest = 0

/** Задания обоих агентов. Если один источник недоступен, его задания остаются из прошлой загрузки. */
export async function loadJobs() {
  const request = ++jobsRequest
  const [claude, codex] = await Promise.allSettled([
    api<JobsResponse>('/api/jobs?engine=claude'),
    api<JobsResponse>('/api/jobs?engine=codex'),
  ])
  if (request !== jobsRequest) return
  const prev = get().jobs
  let claudeJobs = prev.filter((j) => j.engine !== 'codex')
  let codexJobs = prev.filter((j) => j.engine === 'codex')
  // во время обновления старый сервер мог ответить заданиями Desktop — такой ответ не годится
  if (claude.status === 'fulfilled' && claude.value.engine === 'claude') claudeJobs = claude.value.tasks
  if (codex.status === 'fulfilled' && codex.value.engine === 'codex') codexJobs = codex.value.tasks
  set({ jobsLoaded: true, jobs: [...claudeJobs, ...codexJobs].sort((a, b) => (a.created || 0) - (b.created || 0)) })
}

/** Сессии запусков из истории заданий. */
function jobRunSids() {
  const ids = new Set<string>()
  for (const job of get().jobs) for (const run of job.runs) if (run.sid) ids.add(run.sid)
  return ids
}

/** Обычные чаты — без чатов запусков, которые показываются внутри заданий. */
export function useChatSessions(activeDraft?: string) {
  const sessions = useStore((s) => s.sessions)
  const drafts = useStore((s) => s.drafts)
  const jobs = useStore((s) => s.jobs)
  const loaded = useStore((s) => s.jobsLoaded)
  return useMemo(() => chatSessions(sessions, jobs, loaded, drafts, activeDraft), [sessions, jobs, loaded, drafts, activeDraft])
}

/** Задание, которому принадлежит чат запуска. */
export function useJobOf(sid: string | null | undefined) {
  return useStore((s) => {
    if (!sid) return null
    const link = s.sessions.find((x) => x.id === sid)?.job
    return s.jobs.find((j) => link ? jobKey(j) === jobKey(link) : j.runs.some((r) => r.sid === sid)) ?? null
  })
}
window.addEventListener('hashchange', selectFromHash)

// ---------- аккаунты ----------
export function applyAccounts({ accounts, defaultAccount }: AccountsState) {
  set({ accounts, defaultAccount })
}

export async function refreshAccounts() {
  applyAccounts(await api<AccountsState>('/api/accounts'))
}

// Аккаунты и провайдеры — плавающие окна: повторное открытие поднимает уже открытое.
export const toggleAccounts = (open: boolean) => { set({ accountsOpen: open, ...(open ? { sidebar: false } : {}) }); if (open) openWindow('accounts'); else closeWindow('accounts') }
export const toggleProviders = (open: boolean) => { set({ providersOpen: open, ...(open ? { sidebar: false } : {}) }); if (open) openWindow('providers'); else closeWindow('providers') }

export function saveAccountLogin(login: AccountLogin) {
  const existing = get().accountLogins[login.id]
  if (existing && (existing.attempt > login.attempt || (existing.attempt === login.attempt && existing.revision > login.revision))) return
  set((s) => ({ accountLogins: { ...s.accountLogins, [login.id]: login } }))
}

export async function setDefaultAccount(engine: AgentEngine, id: string) {
  if (get().defaultAccount[engine] === id) return
  applyAccounts(await api<AccountsState>('/api/accounts/default', { method: 'POST', json: { engine, id } }))
}

function applySessionAccounts(sid: string, accounts: AccountIds) {
  patchView(sid, () => ({ accounts }))
  patchDraft(sid, { accounts })
  set((s) => ({ sessions: s.sessions.map((session) => session.id === sid ? { ...session, accounts, profile: accounts.claude } : session) }))
  invalidateCaps()
}

export async function setSessionAccount(sid: string, engine: AgentEngine, id: string) {
  const result = await api<{ accounts: AccountIds }>(`/api/sessions/${sid}/account`, { method: 'POST', json: { engine, id } })
  applySessionAccounts(sid, result.accounts)
}

export function useSessionAccountId(sid: string, engine: AgentEngine) {
  return useStore((s) => {
    const session = s.sessions.find((item) => item.id === sid)
    const id = s.views[sid]?.accounts?.[engine] ?? session?.accounts?.[engine] ?? (engine === 'claude' ? session?.profile : null)
    return id && s.accounts.some((account) => account.id === id) ? id : s.defaultAccount[engine] ?? null
  })
}

export function setChatFilter(f: 'all' | 'profile') {
  localStorage.setItem('chatFilter', f)
  set({ chatFilter: f })
}

export function setEngine(e: Engine) {
  localStorage.setItem('engine', e)
  set({ engine: e, sidebar: false })
  // Existing conversations keep their assistant; choosing an account opens a new-chat screen.
  if (get().current && (get().views[get().current!]?.engine || 'claude') !== e) select(null)
}

export async function switchAgent(sid: string, engine: AgentEngine) {
  const cwd = get().views[sid]?.cwd || get().drafts[sid]?.cwd
  const snapshot = await api(`/api/sessions/${sid}/agent`, { method: 'POST', json: { engine, cwd } })
  invalidateCaps()
  handle(snapshot)
  await refreshSessions()
}

export async function newSession(folder: string | null = null, engine: AgentEngine = get().engine, files: Uploaded[] = []) {
  const { current, views, defaultAccount } = get()
  if (current && !files.length && isEmptyDraft(current) && views[current]?.engine === engine
    && projectKey(sessionFolder(views[current])) === projectKey(folder)
    && views[current].accounts?.[engine] === defaultAccount[engine]) {
    toggleSidebar(false)
    return
  }
  const { id, cwd, accounts } = await api<{ id: string; cwd: string; accounts: AccountIds }>('/api/sessions', { method: 'POST', json: { cwd: folder, engine } })
  saveSessionFiles(id, files)
  const draft = { cwd, folder, engine, accounts, title: draftTitle('', !!files.length), updated: Date.now() }
  set({
    drafts: { ...get().drafts, [id]: draft },
    views: { ...get().views, [id]: { sid: id, cwd, folder, accounts, items: [], seq: 0, state: IDLE, prefs: { model: null, mode: engine === 'codex' ? 'acceptEdits' : 'default', effort: null }, loaded: false, engine } },
  })
  select(id)
}

export async function setSessionFolder(sid: string, cwd: string | null) {
  const snapshot = await api<SessionView & { type: 'snapshot' }>(`/api/sessions/${sid}/folder`, { method: 'PATCH', json: { cwd } })
  invalidateCaps()
  handle(snapshot)
}

export function sendMessage(sid: string, text: string, images: Attachment[] = [], files: Uploaded[] = [], skillMentions: string[] = []): boolean {
  if (get().views[sid]?.engine === 'codex' && text.trim() === '/compact' && !images.length && !files.length) {
    compactSession(sid).catch((e) => toast(e.message))
    return true
  }
  const payload = images.map(({ media_type, data }) => ({ media_type, data }))
  const mentions = skillMentions.length ? { skillMentions } : {}
  if (!send({ op: 'send', sid, text, cwd: get().drafts[sid]?.cwd, engine: get().views[sid]?.engine, images: payload, files, ...mentions })) {
    toast('Нет связи с ПК, сообщение не отправлено')
    return false
  }
  const draft = get().drafts[sid]
  if (draft && !draft.sent) patchDraft(sid, { title: draftTitle(text, !!(images.length || files.length)), sent: true, updated: Date.now() })
  const shown = files.length
    ? (text ? text + '\n\n' : '') + ATTACH_MARK + '\n' + files.map((f) => `- ${f.name} — ${f.path} (${fileSize(f.size)})`).join('\n')
    : text
  patchView(sid, (v) => ({ items: [...v.items, { kind: 'user', id: `pending:${Date.now()}`, text: shown, images: images.length, media: images.map((i) => i.url), pending: true, ...mentions }] }))
  if (!tg && 'Notification' in window && Notification.permission === 'default') Notification.requestPermission()
  return true
}

export const stop = (sid: string) => send({ op: 'stop', sid })

export async function compactSession(sid: string): Promise<boolean> {
  const view = get().views[sid]
  if (view?.state.running || view?.state.compacting) {
    toast('Дождитесь окончания ответа')
    return false
  }
  if (view?.engine === 'api') {
    toast('Сжатие истории недоступно для API-провайдеров')
    return false
  }
  if (view?.engine === 'codex') {
    await api(`/api/sessions/${sid}/compact`, { method: 'POST' })
  } else if (!sendMessage(sid, '/compact')) return false
  delete capsCache[`${sid}:${view?.engine || 'claude'}`]
  toast('Сжимаю контекст…')
  return true
}

export function answerPermission(sid: string, token: string, choice: 'allow' | 'always' | 'deny', extra: { message?: string; updated_input?: unknown } = {}) {
  send({ op: 'permission', sid, token, choice, ...extra })
}

export function setPrefs(sid: string, prefs: Partial<Prefs>) {
  if (!send({ op: 'prefs', sid, ...prefs })) toast('Нет связи с ПК, настройки не сохранены')
}

export async function renameSession(sid: string, title: string) {
  await api(`/api/sessions/${sid}`, { method: 'PATCH', json: { title } })
}

export async function deleteSession(sid: string) {
  await api(`/api/sessions/${sid}`, { method: 'DELETE' })
  const unread = new Set(get().unread)
  const running = new Set(get().running)
  unread.delete(sid)
  running.delete(sid)
  set({ unread, running })
  if (get().current === sid) select(null)
}

// ---------- проекты в левой панели ----------
async function setProjectHidden(path: string | null, hidden: boolean, at?: number) {
  set({ hiddenProjects: await api<HiddenProject[]>('/api/projects/hidden', { method: 'POST', json: { path, hidden, at } }) })
}

/** Убрать проект из левой панели. Папка и чаты на диске остаются; новые чаты в папке снова появятся. */
export async function removeProject(path: string | null) {
  const key = projectKey(path)
  const chats = () => chatSessions(get().sessions, get().jobs, get().jobsLoaded, get().drafts) // без чатов запусков заданий
  if (chats().some((s) => get().running.has(s.id) && projectKey(sessionFolder(s)) === key)) {
    toast('В проекте работает чат — дождитесь окончания ответа')
    return
  }
  const previous = get().hiddenProjects.find((project) => projectKey(project.path) === key)
  await setProjectHidden(path, true)
  // Открытый чат удалённого проекта закрываем, чтобы он не висел без места в списке.
  const current = chats().find((s) => s.id === get().current)
  if (current && removedChecker(get().hiddenProjects)(current)) select(null)
  toast(`«${folderLabel(path)}» убран из списка`, {
    label: 'Вернуть',
    run: () => {
      setProjectHidden(path, !!previous, previous?.at).catch((e) => toast(e.message))
    },
  })
}

/** Вернуть в панель чаты удалённого проекта. */
export async function restoreProject(path: string | null) {
  await setProjectHidden(path, false)
  toast(`«${folderLabel(path)}» снова в списке`)
}

/** Картинка в просмотрщике. local — путь на ПК (грузится через /api/file), path — что скачивать. */
export type LightboxImage = { src: string; local?: boolean; name?: string; path?: string }
export const openLightbox = (src: string) => set({ lightbox: { images: [{ src }], index: 0 } })
/** Несколько картинок: листаются в просмотрщике, открывается index. */
export const openGallery = (images: LightboxImage[], index = 0) =>
  set({ lightbox: images.length ? { images, index: Math.min(Math.max(0, index), images.length - 1) } : null })
export const closeLightbox = () => set({ lightbox: null })

export const toggleSidebar = (v?: boolean) => set({ sidebar: v ?? !get().sidebar })

// ---------- возможности сессии: скиллы, команды, агенты, MCP, контекст ----------
const capsCache: Record<string, { at: number; data: Caps }> = {}
const capsPending: Record<string, Promise<Caps>> = {}

export function invalidateCaps() {
  for (const sid of Object.keys(capsCache)) delete capsCache[sid]
}

export function loadCaps(sid: string, force = false): Promise<Caps> {
  const cwd = get().views[sid]?.cwd || get().drafts[sid]?.cwd || ''
  const key = `${sid}:${get().views[sid]?.engine || 'claude'}:${cwd}`
  const hit = capsCache[key]
  if (!force && hit && Date.now() - hit.at < 5 * 60_000) return Promise.resolve(hit.data)
  if (!force && key in capsPending) return capsPending[key]
  const p = api<Caps>(`/api/sessions/${sid}/caps?cwd=${encodeURIComponent(cwd)}`)
    .then((data) => {
      capsCache[key] = { at: Date.now(), data }
      return data
    })
    .finally(() => delete capsPending[key])
  capsPending[key] = p
  return p
}
