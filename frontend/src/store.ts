import { useMemo } from 'react'
import { create } from 'zustand'
import { api, ApiError, getToken, setToken } from './api'
import { ACTIVE, focusAgent, handleAgentsMessage } from './agents'
import { ATTACH_MARK, fileSize, saveSessionFiles, type Uploaded } from './lib/files'
import { draftTitle, loadDrafts, saveDrafts, type Draft } from './lib/drafts'
import type { Attachment } from './lib/images'
import { cacheActive, clearCache, forgetHistory, onCacheReset, pruneCachedChats, readHistory, readList, savedCacheScope, setCacheScope, writeHistory, writeList, type CachedHistory, type CachedList } from './lib/chat-cache'
import { notifyChatSnapshot, receiveChatMedia, resetChatMedia } from './lib/chat-media'
import { applyItemTokens, applyListDelta, mergeHistoryItems, parseDelta, parseFullSync, readSnapshotCache } from './lib/chat-sync'
import { haptic, tg } from './lib/telegram'
import { closeWindow, openWindow } from './lib/windows'
import { applyUpdateStatus } from './update'
import { chatSessions, hiddenFromProjects, jobKey, projectKey, projectOfSession, sessionFolder } from './lib/sessions'
import type { AccountIds, AccountInfo, AccountLogin, AccountsState, AgentEngine, Caps, HiddenProject, Item, Job, KnownFolder, LimitWait, Meta, OfficeAgent, OfficeEvent, Orchestrator, Prefs, Project, RunState, SessionInfo, SessionView } from './types'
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
  projects: Project[] // проекты с папками (data/projects.json)
  knownFolders: KnownFolder[] // папки из PROJECT_ROOTS — подсказки в выборе папки
  hiddenProjects: HiddenProject[] // скрытые проекты в старом формате «папка → момент скрытия»
  // окно проекта: id null — новый проект; sessionId — пустой чат, который привяжется к созданному проекту
  projectDialog: { id: string | null; sessionId?: string | null } | null
  sessions: SessionInfo[]
  running: Set<string>
  unread: Set<string>
  current: string | null
  views: Record<string, SessionView>
  drafts: Record<string, Draft> // новые чаты до их появления в списке сервера
  toast: Toast | null
  toolDrawer: boolean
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
  engine: AgentEngine // агент для новых чатов: Claude, Codex или API-провайдер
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

/** Агент для новых чатов из прошлой сессии: Claude, Codex или API-провайдер. */
function savedEngine(): AgentEngine {
  const saved = localStorage.getItem('engine')
  return saved === 'codex' || saved === 'api' ? saved : 'claude'
}

export const useStore = create<Store>(() => ({
  // Сохранённый scope = прошлый успешный вход: показываем устройство сразу, вход проверим в фоне.
  auth: savedCacheScope() ? 'in' : 'unknown',
  totp: false,
  conn: 'offline',
  meta: null,
  projects: [],
  knownFolders: [],
  hiddenProjects: [],
  projectDialog: null,
  sessions: [],
  ...savedActivity(),
  current: null,
  views: {},
  drafts: loadDrafts(),
  toast: null,
  toolDrawer: false,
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
  defaultAccount: { claude: null, codex: null, api: null },
  accountLogins: {},
  accountsOpen: false,
  providersOpen: false,
  chatFilter: localStorage.getItem('chatFilter') === 'profile' ? 'profile' : 'all',
  engine: savedEngine(),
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

// ---------- офлайн-кеш списков и историй ----------
/** Привязка кеша к пользователю сервера из chatCacheScope успешного входа; null — старый сервер или выход. */
let cacheScope: string | null = savedCacheScope()
/** Неизменяемые базы историй: sid → последний склеенный серверный снимок; отдельно от views. */
const historyBases = new Map<string, CachedHistory>()
/** Sid с прочитанной базой (даже пустой): до resync IndexedDB не перечитываем. */
const baseLoaded = new Set<string>()
/** Sid, для которых ждём серверный снимок после его завершения (running:false), чтобы
 *  обновить кеш без лишних повторных подписок; снятие — при снимке, сбросе и удалении чата. */
const finishRequested = new Set<string>()
/** Неизменный кеш списка отдельно от экранного состояния: дельты накладываются на него. */
let cachedList: CachedList | null = null
/** Поколение данных: растёт при сбросе и новом входе — запоздалые ответы отсеиваются. */
let dataEpoch = 0
/** Готовность кеша списка: первый запрос списка ждёт её, чтобы сразу уйти на since. */
let listReady: Promise<void> = Promise.resolve()
/** Сохранённая сессия уже восстановлена локально на этом экране: повторные проверки /me
 *  не перечитывают boot и не перетирают живой экран устаревшей копией. Сбрасывается выходом. */
let localRestored = false

/** Небольшой снимок метаданных для первого кадра офлайн: проекты, meta и подсказки папок. */
const BOOT_KEY = 'chatCache:boot:v1'
type CachedBoot = { scope: string; meta: Meta; projects: Project[]; knownFolders: KnownFolder[] }

function readCachedBoot(): CachedBoot | null {
  if (!cacheActive()) return null // кеш выключен — boot-снимок не читаем
  try {
    const value = JSON.parse(localStorage.getItem(BOOT_KEY) || 'null')
    if (!value || value.scope !== cacheScope || !value.meta || !Array.isArray(value.projects) || !Array.isArray(value.knownFolders)) return null
    return value as CachedBoot
  } catch { return null }
}

function writeCachedBoot(meta: Meta, projects: Project[], knownFolders: KnownFolder[]) {
  if (!cacheScope || !cacheActive()) return
  try { localStorage.setItem(BOOT_KEY, JSON.stringify({ scope: cacheScope, meta, projects, knownFolders })) }
  catch { /* localStorage переполнен — чаты всё равно откроются без проектов */ }
}

/** Синхронный выход из кеша пользователя: состояние и scope отпускаем сразу,
 *  clearCache(false) захватывает scope сам и добирает IndexedDB в фоне без оповещений.
 *  Состояние старого пользователя (проекты, папки, таймеры повторов) сбрасывается здесь же. */
function resetChatCache() {
  dataEpoch++
  localRestored = false
  resetChatMedia()
  pendingEvents = []
  flushScheduled = false
  cachedList = null
  cacheScope = null
  historyBases.clear()
  baseLoaded.clear()
  finishRequested.clear()
  sessionsRequest++
  sessionsBusy = null
  sessionsBusyEpoch = -1
  clearTimeout(initialRetryTimer)
  initialRetryTimer = undefined
  initialRetryDelay = 0
  clearInterval(pingTimer)
  subscribeOrder.clear() // отложенные чтения readHistory прошлой сессии сами отсеиваются эпохой
  set({ projects: [], knownFolders: [], hiddenProjects: [] })
  void clearCache(false)
  setCacheScope(null) // библиотека стирает свой scope и boot; чужую привязку другого окна не трогаем
}

/** Подписка на события кеша других вкладок и настроек: выход соседней вкладке сообщается
 *  событием logout, её свежий boot не уничтожаем; очистка/выключение/включение стёртого scope
 *  отпускают экранную память, но экран, черновики и вход не трогают. */
onCacheReset((kind) => {
  if (kind === 'logout') { onAuthLost(); return }
  // disable/clear/enable: данные кеша обнулены — синхронная память тоже
  cachedList = null
  historyBases.clear()
  baseLoaded.clear()
  finishRequested.clear()
  subscribeOrder.clear() // отложенные чтения readHistory устаревшего scope сами отсеиваются эпохой
  sessionsRequest++ // запоздалые ответы HTTP-списка после очистки не применяем
})

/** Убрать данные чата из кеша и views; черновик остаётся — он жив до подтверждения сервером. */
function dropCachedChat(sid: string) {
  historyBases.delete(sid)
  baseLoaded.delete(sid)
  finishRequested.delete(sid)
  void forgetHistory(sid)
  const views = { ...get().views }
  delete views[sid]
  set({ views })
}

/** Ручная перепроверка: базы сброшены, запрошен полный список (in-flight ответ отброшен)
 *  и полная подписка текущего чата без префикса. */
export async function resyncChatCache(): Promise<void> {
  const epoch = dataEpoch
  // кеш списка не обнуляем: сироты после удаления на сервере стёрты applyServerList по прежнему списку
  if (!await loadSessions(true) || epoch !== dataEpoch || get().auth !== 'in') return // неудача — данные сохраняем
  // базы сбрасываем только после успешного списка — до переподписки текущего чата
  historyBases.clear()
  baseLoaded.clear()
  finishRequested.clear()
  const sid = get().current
  if (sid && get().auth === 'in') await subscribeChat(sid, true)
}

/** Запросить исходную строку картинки по ключу omnex-media этого подключения. */
export function requestChatMedia(sid: string, key: string): boolean {
  return send({ op: 'chat_media', sid, key })
}

/** Список из кеша показываем сразу после входа, параллельно метаданным. */
async function restoreCachedList() {
  const epoch = dataEpoch
  const cached = await readList()
  if (!cached || epoch !== dataEpoch || get().auth !== 'in' || cachedList) return
  cachedList = cached
  if (!get().sessions.length) set({ sessions: cached.sessions })
}

// ---------- вход ----------
let authChecking: Promise<void> | null = null
/** Поколение входа: растёт при выходе и потере авторизации. Успехи и ошибки проверок
 *  (/me, Telegram, login) прошлых поколений не применяются к новому состоянию. */
let loginGen = 0
/** Повтор проверки входа с ограниченным backoff: локальную историю не теряем, ждём сеть. */
let authRetryTimer: number | undefined
let authRetryDelay = 0
/** Сохранённый вход ещё не подтверждён сервером: по online и таймеру повторяем /me. */
let confirmPending = false

/** React StrictMode вызывает эффект дважды: параллельная проверка переиспользуется,
 *  второй запуск не дублируется; выход обрывает проверку — следующий вызов начинается заново. */
export function checkAuth(): Promise<void> {
  if (!authChecking) {
    const running = checkAuthOnce()
    authChecking = running
    // снимаем только свой промис: выход мог уже обнулить связку, новый запуск не мешаем
    void running.finally(() => { if (authChecking === running) authChecking = null })
  }
  return authChecking
}

/** Повторная проверка входа с общим экспоненциальным backoff 1..30с: повторяем даже при
 *  auth 'in' без scope (старый сервер, потеря связи) — вход подтверждается заново. */
function scheduleAuthRetry() {
  if (authRetryTimer !== undefined) return // повтор уже назначен
  confirmPending = true
  authRetryDelay = Math.min(30_000, authRetryDelay ? authRetryDelay * 2 : 1_000)
  authRetryTimer = window.setTimeout(() => {
    authRetryTimer = undefined
    if (get().auth === 'in') void checkAuth()
  }, authRetryDelay)
}

/** Повтор авторизации больше не нужен: вход подтвердился или пользователь вышел. */
function stopAuthRetry() {
  clearTimeout(authRetryTimer)
  authRetryTimer = undefined
  authRetryDelay = 0
  confirmPending = false
}

window.addEventListener('online', () => {
  // Вернулась сеть при сохранённом входе: повтор без ожидания backoff
  if (confirmPending && get().auth === 'in') {
    clearTimeout(authRetryTimer)
    authRetryTimer = undefined
    authRetryDelay = 0
    void checkAuth()
  }
})

async function checkAuthOnce() {
  const gen = loginGen
  const stale = () => gen !== loginGen // пока ждали ответ, вышли или вошли заново
  if (tg) {
    // Mini App: входим подписанными данными Telegram, без пароля
    try {
      const { token, chatCacheScope } = await api<{ token: string; chatCacheScope?: string }>('/api/auth/telegram', { method: 'POST', json: { init_data: tg.initData } })
      if (stale()) return
      setToken(token)
      stopAuthRetry()
      if ((chatCacheScope ?? null) !== cacheScope && cacheScope) {
        // Сервер сменил привязку пользователя: старый экран и его метаданные не показываем
        socket?.close()
        socket = null
        resetChatCache()
        set({ views: {}, sessions: [], current: null, meta: null, projects: [], knownFolders: [], hiddenProjects: [] })
      }
      cacheScope = chatCacheScope ?? null
      set({ auth: 'in' })
      start()
      return
    } catch (e: any) {
      if (stale()) return
      setToken(null)
      toast(e.message || 'Не удалось войти через Telegram')
    }
  }
  // Прошлый вход сохранён: интерфейс и кэш уже на экране, /auth/me лишь подтверждает вход в фоне.
  // До подтверждения не запускаем сокет и сетевые загрузки — только локальное восстановление;
  // повторные проверки его не повторяют: живой экран устаревшим boot не перетираем.
  const optimistic = get().auth === 'in' && !!cacheScope
  if (optimistic && !localRestored) restoreLocalSession()
  try {
    // Зависшая сеть не держит проверку вечность: AbortSignal.timeout рвёт запрос сам,
    // промах уходит в повтор по backoff или событию online.
    const me = await api<{ authenticated: boolean; totp: boolean; chatCacheScope?: string }>('/api/auth/me', { signal: AbortSignal.timeout(15_000) })
    if (stale()) return
    if (!me.authenticated) {
      // форма входа помнит про включённую на сервере обязательную 2FA
      onAuthLost(me.totp)
      return
    }
    const nextScope = me.chatCacheScope ?? null
    if (nextScope !== cacheScope && cacheScope) {
      // Сервер теперь привязан к другому пользователю/конфигурации: старый кэш не показываем
      socket?.close()
      socket = null
      resetChatCache()
      set({ views: {}, sessions: [], current: null, meta: null, projects: [], knownFolders: [], hiddenProjects: [] })
    }
    stopAuthRetry()
    cacheScope = nextScope
    set({ auth: 'in', totp: me.totp })
    start()
  } catch (e) {
    if (stale()) return
    if (e instanceof ApiError && e.status === 401) {
      onAuthLost()
      return
    }
    // сети нет или она очень медленная: остаёмся на текущем и повторяем проверку —
    // в том числе при auth 'in' без scope (старый сервер), например после потери связи
    if (get().auth === 'in') {
      scheduleAuthRetry()
      return
    }
    set({ auth: 'out' })
    toast('Сервер на ПК недоступен')
  }
}

export async function login(username: string, password: string, code: string) {
  const gen = loginGen + 1 // эта форма закрывает предыдущую проверку; её запоздалый ответ не применяем
  loginGen = gen
  const result = await api<{ ok?: boolean; chatCacheScope?: string }>('/api/auth/login', { method: 'POST', json: { username, password, code } })
  if (gen !== loginGen) return // пока ждали сервер, вышел или вошли заново
  stopAuthRetry()
  cacheScope = result?.chatCacheScope ?? null
  set({ auth: 'in' })
  start()
}

/** Выход: POST с действующим токеном уходит сразу, локальное состояние завершается не дожидаясь ответа. */
export async function logout() {
  const request = api('/api/auth/logout', { method: 'POST' }).catch(() => {})
  onAuthLost()
  return request
}

/** Немедленный выход из сеанса: токен, сокет и все таймеры гасим сразу, состояние старого
 *  пользователя сбрасываем (черновики не трогаем), поколение входа закрываем для ответов. */
function onAuthLost(totp?: boolean) {
  loginGen++
  stopAuthRetry()
  authChecking = null // незавершённая проверка прошлого поколения больше не связывает новые вызовы
  setToken(null)
  socket?.close()
  socket = null
  resetChatCache()
  set({
    auth: 'out', conn: 'offline', meta: null, projects: [], knownFolders: [], hiddenProjects: [],
    running: new Set(), unread: new Set(), accounts: [], defaultAccount: { claude: null, codex: null, api: null },
    accountsOpen: false, accountLogins: {},
    views: {}, sessions: [], current: null,
    ...(typeof totp === 'boolean' ? { totp } : {}),
  })
}

// ---------- данные ----------
/** Локальное восстановление сохранённого входа: boot-снимок, список из кеша и чат по хешу
 *  в режиме сохранённой копии. Сокет и сетевые запросы не запускаем — их стартует start()
 *  после подтверждения /me; при недоступной сети локальная история остаётся на экране. */
function restoreLocalSession() {
  const epoch = ++dataEpoch
  localRestored = true
  const boot = readCachedBoot()
  if (boot) {
    set({ meta: boot.meta, knownFolders: boot.knownFolders })
    applyProjects(boot.projects)
  }
  listReady = restoreCachedList() // первый запрос списка ждёт её, чтобы сразу уйти на since
  // Открытый из сохранённого списка чат показываем до ответа сети.
  void listReady.then(() => {
    if (epoch !== dataEpoch || get().auth !== 'in') return
    selectFromHash()
  }).catch(() => {})
}

/** Сетевой старт подтверждённого входа: сокет, аккаунты, метаданные, список и задания. */
function start() {
  const epoch = ++dataEpoch
  localRestored = true // экран восстановлен этим стартом: реконнект старый boot не перечитывает
  clearTimeout(initialRetryTimer)
  initialRetryTimer = undefined
  initialRetryDelay = 0
  setCacheScope(cacheScope)
  connect()
  refreshAccounts().catch((e) => {
    // устаревший 401 прошлого поколения не трогает новое состояние
    if (epoch !== dataEpoch || get().auth !== 'in') return
    if (e instanceof ApiError && e.status === 401) onAuthLost()
  })
  // Сеть догружаем параллельно с показом кэша: медленный /api/meta не задерживает список и чат.
  // Провал стартовой загрузки повторяется таймером — офлайн-старт не остаётся без свежего списка.
  void loadServerMeta(epoch).then((ok) => { if (!ok) scheduleInitialRetry(epoch) })
  listReady = restoreCachedList() // первый запрос списка ждёт кеш, чтобы сразу уйти на since
  // Открытый из сохранённого списка чат показываем до ответа сети, а не после всех HTTP-загрузок
  void listReady.then(() => {
    if (epoch !== dataEpoch || get().auth !== 'in') return
    selectFromHash()
  }).catch(() => {})
  void refreshSessions().then((ok) => { if (!ok) scheduleInitialRetry(epoch) })
  void loadJobs()
  if (epoch !== dataEpoch || get().auth !== 'in') return
  void loadScenarios()
}

/** Метаданные, проекты и папки с сервера; успех записывается в boot-снимок. Возвращает успех. */
async function loadServerMeta(epoch: number): Promise<boolean> {
  try {
    // Зависшая сеть не держит стартовую загрузку: общий таймаут рвёт все три GET разом
    const signal = AbortSignal.timeout(15_000)
    const [meta, projects, knownFolders] = await Promise.all([
      api<Meta>('/api/meta', { signal }), api<Project[]>('/api/projects', { signal }), api<KnownFolder[]>('/api/projects/known-folders', { signal }),
    ])
    if (epoch !== dataEpoch || get().auth !== 'in') return false
    set({ meta, knownFolders })
    applyProjects(projects)
    writeCachedBoot(meta, projects, knownFolders)
    return true
  } catch (e) {
    if (e instanceof ApiError && e.status === 401 && epoch === dataEpoch && get().auth === 'in') onAuthLost()
    return false
  }
}

/** Повтор стартовой загрузки после провала (офлайн-старт): список с since и метаданные.
 *  Таймер с ограниченным backoff; дубликаты отсекаются, выход сбрасывает повтор. */
let initialRetryTimer: number | undefined
let initialRetryDelay = 0

function scheduleInitialRetry(epoch: number) {
  if (initialRetryTimer !== undefined || epoch !== dataEpoch || get().auth !== 'in') return
  initialRetryDelay = Math.min(15_000, initialRetryDelay ? initialRetryDelay * 2 : 2_000)
  initialRetryTimer = window.setTimeout(() => {
    initialRetryTimer = undefined
    if (epoch !== dataEpoch || get().auth !== 'in') return
    void loadServerMeta(epoch).then((metaOk) => { if (!metaOk) scheduleInitialRetry(epoch) })
    void refreshSessions().then((ok) => { if (!ok) scheduleInitialRetry(epoch) })
  }, initialRetryDelay)
}

/** Проекты с сервера: список и производный список скрытых папок для старой проверки «убрано из панели». */
export function applyProjects(projects: Project[]) {
  // Черновик из прошлой версии не знает своего проекта: находим его по папке, как сервер при переносе чатов.
  const drafts = Object.fromEntries(Object.entries(get().drafts).map(([id, draft]) =>
    [id, draft.projectId === undefined ? { ...draft, projectId: projectOfSession(draft, projects)?.id } : draft]))
  set({ projects, drafts, hiddenProjects: hiddenFromProjects(projects) })
}

let sessionsRequest = 0
/** Выполняющийся запрос списка: параллельные вызовы присоединяются к нему, а запрос старого
 *  поколения данных не блокирует новый старт (иначе зависший запрос держал бы всю сессию). */
let sessionsBusy: Promise<boolean> | null = null
let sessionsBusyEpoch = -1
let sessionsAgain = false

/** Список сессий. Новый сервер отвечает версиями: ?sync=1&since=<version> даёт дельту, первый
 *  запрос или промах — полный снимок; при выключенном кеше и на старом сервере — обычный
 *  /api/sessions. Дельты накладываются на неизменный cachedList. События sessions_changed во
 *  время запроса не теряются: список перечитывается сразу после текущего. Первый запрос ждёт
 *  готового списка, чтобы при наличии базы сразу уйти на since одним запросом. Возвращает успех
 *  последнего запроса: провал повторяет таймер, успешный старт hello не дублирует. */
export function refreshSessions(): Promise<boolean> {
  const epoch = dataEpoch
  if (sessionsBusy && sessionsBusyEpoch === epoch) { sessionsAgain = true; return sessionsBusy }
  const running: Promise<boolean> = (async () => {
    let ok = false
    do {
      sessionsAgain = false
      ok = await loadSessions(false)
    } while (sessionsAgain && get().auth === 'in' && epoch === dataEpoch)
    return ok
  })()
  // Завершение старого запроса не гасит уже начавшийся новый
  void running.finally(() => { if (sessionsBusy === running) sessionsBusy = null })
  sessionsBusy = running
  sessionsBusyEpoch = epoch
  return running
}

async function loadSessions(retryFull: boolean): Promise<boolean> {
  const epoch = dataEpoch
  await listReady // без готовности списка Since не выбрать: иначе лишний полный запрос на reload
  if (epoch !== dataEpoch || get().auth !== 'in') return false // ожидание переживало смену эпохи
  const request = ++sessionsRequest
  try {
    // Кеш списка живёт только при активном кеше: выключенный режим всегда спрашивает сервер целиком
    const sync = cacheActive()
    const version = cachedList?.version
    let url = '/api/sessions'
    if (sync) url = version && !retryFull ? `/api/sessions?sync=1&since=${encodeURIComponent(version)}` : '/api/sessions?sync=1'
    const body = await api<unknown>(url, { signal: AbortSignal.timeout(15_000) }) // зависшая сеть не держит загрузку списка вечно
    if (epoch !== dataEpoch || request !== sessionsRequest || get().auth !== 'in') return false // запоздалый ответ
    if (!sync) {
      if (!Array.isArray(body)) return false // старый сервер: прежний плоский список без версий
      applyServerList(body as SessionInfo[], '')
      return true
    }
    const full = parseFullSync(body)
    if (full) {
      applyServerList(full.sessions, full.version)
      // Полный снимок зачистит дисковых сирот по живому списку — ждём зачистку до подписки resync
      await pruneCachedChats(new Set(full.sessions.map((s) => s.id)))
      return true
    }
    const delta = parseDelta(body)
    const merged = delta && cachedList ? applyListDelta(cachedList.sessions, delta) : null
    if (!merged) {
      // непригодная дельта или потерянная база — полная загрузка вместо дельты
      if (!retryFull) return loadSessions(true)
      return false
    }
    applyServerList(merged, delta!.version)
    return true
  } catch (e) {
    // устаревший 401 прошлого поколения не трогает новое состояние
    if (epoch !== dataEpoch || get().auth !== 'in') return false
    if (e instanceof ApiError && e.status === 401) onAuthLost()
    return false
  }
}

/** Подтверждённый сервером список заменяет экранное состояние и кеш; черновики удаляются
 *  только здесь — до подтверждения они остаются. Удалённые чаты уносят views и кеш. */
function applyServerList(sessions: SessionInfo[], version: string) {
  const prev = cachedList
  cachedList = { version, sessions }
  const live = new Set(sessions.map((s) => s.id))
  // Без прежнего списка удалённых не видно: сравниваем с экранной сессией прошлой загрузки
  const removed = (prev ? prev.sessions : get().sessions).filter((s) => !live.has(s.id)).map((s) => s.id)
  if (get().current && removed.includes(get().current!)) select(null)
  for (const sid of removed) dropCachedChat(sid)
  const drafts = { ...get().drafts }
  for (const session of sessions) delete drafts[session.id]
  set({ sessions, drafts })
  // версия детерминирована: при той же версии содержимое то же, переписывать кеш нечем
  if (!prev || prev.version !== version) void writeList(cachedList)
}

// ---------- WebSocket ----------
let socket: WebSocket | null = null
let pingTimer: number | undefined

function connect() {
  if (socket || get().auth !== 'in') return // выход и неподтверждённый вход сокет не получают
  const gen = loginGen
  set({ conn: 'connecting' })
  const proto = location.protocol === 'https:' ? 'wss' : 'ws'
  const ws = new WebSocket(`${proto}://${location.host}/api/ws`)
  socket = ws
  ws.onopen = () => {
    // onopen старого сокета после выхода или другого входа на новое состояние не влияет
    if (socket !== ws || gen !== loginGen) return
    const token = getToken()
    if (token) ws.send(JSON.stringify({ op: 'auth', token }))
    set({ conn: 'online' })
    const sid = get().current
    if (sid) void subscribeChat(sid)
    clearInterval(pingTimer)
    pingTimer = window.setInterval(() => send({ op: 'ping' }), 25000)
  }
  ws.onmessage = (e) => { if (socket === ws) handle(JSON.parse(e.data)) } // сообщения старого сокета игнорируем
  ws.onclose = (e) => {
    if (socket !== ws) return
    socket = null
    clearInterval(pingTimer)
    resetChatMedia() // ссылки на картинки живут только пока подписка этого подключения
    set({ conn: 'offline' })
    if (e.code === 4401) return onAuthLost()
    if (get().auth !== 'in') return
    // Ждущие снимки finish-подписок этого подключения не придут — ожидания снимаем
    finishRequested.clear()
    // Переподключение — через полную проверку входа (/me сверяет scope и 401 до сокета),
    // а не слепым реконнектом; backoff общий у auth-повторов
    scheduleAuthRetry()
  }
}

document.addEventListener('visibilitychange', () => {
  // мобильные браузеры рвут сокет в фоне — при возврате переподключаемся через проверку входа:
  // /me сверяет scope и авторизацию до сокета, слепой connect не запускаем
  if (document.visibilityState === 'visible' && !socket && get().auth === 'in') void checkAuth()
  markCurrentRead()
})

function send(msg: Record<string, unknown>): boolean {
  if (socket?.readyState !== WebSocket.OPEN) return false
  socket.send(JSON.stringify(msg))
  return true
}

/** Подписка только для актуального текущего чата: auth и сокет проверяются до readHistory
 *  и после него, плюс поколение, номер подписки и неизменный сокет — запоздалые вызовы
 *  отсеиваются. Новый черновик IDB не ждёт: базы у него нет. forceFull — переподписка без
 *  префикса, когда база не совпала с серверной или сброшена вручную. */
const subscribeOrder = new Map<string, number>()

async function subscribeChat(sid: string, forceFull = false) {
  const order = (subscribeOrder.get(sid) ?? 0) + 1
  subscribeOrder.set(sid, order)
  const epoch = dataEpoch
  const ws = socket
  // фоновый снимок finish-подписки: серверный ответ должен обновить и экран открытого чата,
  // иначе старый кеш переживёт перезагрузку; подписка на неактивный sid остаётся в силе
  const stale = () => subscribeOrder.get(sid) !== order || epoch !== dataEpoch || socket !== ws || get().auth !== 'in'
    || (get().current !== sid && !finishRequested.has(sid))
  // у нового черновика базы нет и IDB не ждём — подписка уходит сразу с cache:{}
  let cachedHistory: CachedHistory | null = null
  if (!forceFull && !get().drafts[sid] && cacheActive() && !baseLoaded.has(sid)) {
    cachedHistory = await readHistory(sid)
    if (stale()) return
    if (cachedHistory) historyBases.set(sid, cachedHistory)
    baseLoaded.add(sid)
  }
  // Без сети или пока снимок в пути показываем сохранённую историю; снимок заменит её склейкой.
  if (cachedHistory && get().current === sid) {
    const view = get().views[sid]
    if (view && !view.loaded) {
      set({ views: { ...get().views, [sid]: { ...view, items: cachedHistory.items, loaded: true } } })
    }
  }
  if (stale() || socket?.readyState !== WebSocket.OPEN) return
  const msg: Record<string, unknown> = { op: 'subscribe', sid, cwd: get().drafts[sid]?.cwd }
  if (cacheActive()) {
    const base = forceFull ? undefined : historyBases.get(sid)
    msg.cache = base ? { count: base.items.length, version: base.version, previous: base.previous } : {}
  }
  send(msg)
  // Finish-снимок завершённого чата, с которого уже ушли: сервер обрабатывает запросы
  // последовательно и снимок всё равно придёт — отписываемся сразу после подписки
  if (finishRequested.has(sid) && get().current !== sid) send({ op: 'unsubscribe', sid })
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
  resync.forEach((sid) => void subscribeChat(sid))
}

/** Склейка снимка с блоком cache. Базу считаем пригодной только при точном совпадении
 *  baseCount с длиной базы и baseVersion с её version либо previous; иначе суффикс не
 *  применяем и просим полный снимок без префикса. В IDB пишем только подтверждённый
 *  серверный снимок и только когда он отличается от сохранённого — события напрямую
 *  не кэшируются и на каждую дельту база не переписывается. */
function stitchSnapshot(m: any): Item[] | null {
  const items: Item[] = Array.isArray(m.items) ? m.items : []
  if (!m.cache) return items // обычный снимок без блока cache — ведём себя как раньше
  const cache = readSnapshotCache(m.cache)
  if (cache && cache.baseCount > 0) {
    const base = historyBases.get(m.sid)
    const ok = base && ((cache.baseCount === base.items.length && cache.baseVersion === base.version)
      || (cache.baseCount === base.items.length - 1 && cache.baseVersion === base.previous))
    if (!ok) {
      historyBases.delete(m.sid)
      void subscribeChat(m.sid, true)
      return null
    }
  } else if (!cache) {
    // блок cache прислан, но непригоден — доверяем только полному снимку
    void subscribeChat(m.sid, true)
    return null
  }
  const stitched = mergeHistoryItems(historyBases.get(m.sid)?.items ?? null, cache!.baseCount, items)
  const restored = applyItemTokens(stitched, cache!.tokens, cache!.permissionIds, cache!.baseCount)
  // Маркеры 'cached-permission:...' в префиксе не восстановлены — база непригодна:
  // убираем её и просим полный снимок без префикса
  if (restored.slice(0, cache!.baseCount).some((x) => x.kind === 'permission' && x.id.startsWith('cached-permission:'))) {
    historyBases.delete(m.sid)
    void subscribeChat(m.sid, true)
    return null
  }
  const confirmed: CachedHistory = { version: cache!.version, previous: cache!.previous, items: restored }
  const prev = historyBases.get(m.sid)
  historyBases.set(m.sid, confirmed)
  baseLoaded.add(m.sid)
  if (!prev || prev.version !== confirmed.version) void writeHistory(m.sid, confirmed)
  return restored
}

function handle(m: any) {
  // запоздалые сообщения сокета после выхода пользователя не применяем
  if (get().auth !== 'in') return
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
      if (Array.isArray(m.projects)) applyProjects(m.projects)
      if (m.uiPrefs && typeof m.uiPrefs === 'object') applyServerPrefs(m.uiPrefs, true)
      // Личные подгрузки после переподключения: офис догружаем (могли пропустить события),
      // списком занимается сам start/повтор — hello его не дублирует; провал списка
      // повторяет scheduleInitialRetry. Сценарии грузит старт, здесь их не повторяем.
      loadOffice()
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
    case 'projects_changed':
      if (Array.isArray(m.items)) applyProjects(m.items)
      break
    case 'snapshot': {
      const background = get().current !== m.sid
      // Запоздалый кеш-снимок чужого чата не показываем; ожидаемый снимок finish-подписки
      // склеивается и обновляет кеш, экран фонового чата не трогаем
      if (background && m.cache && !finishRequested.has(m.sid)) break
      const items = stitchSnapshot(m)
      if (!items) break // база не совпала: ждём полный снимок без префикса
      finishRequested.delete(m.sid)
      if (background && m.cache) break
      notifyChatSnapshot(m.sid)
      const pending = (get().views[m.sid]?.items || []).filter((x) => x.kind === 'user' && x.pending)
      set({
        views: {
          ...get().views,
          [m.sid]: { sid: m.sid, cwd: m.cwd, folder: m.folder, projectId: m.projectId ?? null, items: [...items, ...pending], seq: m.seq, state: m.state, prefs: m.prefs, loaded: true, engine: m.engine, unified: m.unified, accounts: m.accounts ?? get().views[m.sid]?.accounts },
        },
      })
      const { current, drafts, sessions } = get()
      const draft = drafts[m.sid]
      // Ссылка на пустой чат может открыться и в другой вкладке, где ещё нет черновика.
      if (m.cwd && (draft || (m.unified && !items.length && m.sid === current && !sessions.some((s) => s.id === m.sid)))) {
        const info = { cwd: m.cwd, folder: m.folder, projectId: m.projectId ?? null, engine: m.engine, accounts: m.accounts }
        const previous = draft ?? { title: '', updated: Date.now() }
        set({ drafts: { ...drafts, [m.sid]: { ...previous, ...info } } })
      }
      if (m.sid === get().current && m.engine && m.engine !== get().engine) {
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
        // Ход завершён: обновить кеш серверным снимком с известным префиксом — на каждое
        // событие потока это не делается. Только текущий чат или чат, открытый в этом
        // сеансе (есть база или экран); выключенный кеш не трогаем.
        if (cacheActive() && (m.sid === get().current || historyBases.has(m.sid) || get().views[m.sid])
          && !finishRequested.has(m.sid)) {
          finishRequested.add(m.sid)
          void subscribeChat(m.sid)
        }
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
    case 'cache_denied': {
      // сервер отказал в кеш-подписке: чат удалён или папка закрыта — стираем историю и уходим из чата
      toast(m.text)
      const sid = typeof m.sid === 'string' ? m.sid : null
      if (sid && get().current === sid) select(null)
      if (sid) dropCachedChat(sid)
      break
    }
    case 'chat_media':
      receiveChatMedia(m)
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
  const engine = (sid ? get().views[sid]?.engine || session?.engine : null) || null
  if (engine) localStorage.setItem('engine', engine)
  set({ current: sid, sidebar: false, page: 'chat', ...(engine ? { engine } : {}) })
  if (sid) {
    if (!get().views[sid]) {
      set({
        views: {
          ...get().views,
          [sid]: { sid, cwd: session?.cwd ?? null, folder: sessionFolder(session), projectId: session?.projectId ?? null, accounts: session?.accounts, items: [], seq: 0, state: IDLE, prefs: { model: null, mode: 'default', effort: null }, loaded: false, engine: engine || get().engine },
        },
      })
    }
    void subscribeChat(sid)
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

/** Чаты, которые закончили ход, но ждут своих субагентов: те ещё работают в фоне. */
export function useAwaitingChats(): Set<string> {
  // Активность приходит часто — перерисовываемся, только когда меняется сам список.
  const ids = useStore((s) => Object.values(s.office.agents)
    .filter((a) => !s.running.has(a.sid) && a.subagents.some((n) => n.kind === 'agent' && (ACTIVE as string[]).includes(n.status ?? '')))
    .map((a) => a.sid).sort().join(' '))
  return useMemo(() => new Set(ids ? ids.split(' ') : []), [ids])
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

type JobsResponse = { engine?: AgentEngine; tasks: Job[] }
let jobsRequest = 0

/** Задания Claude, Codex и API-провайдеров. Если один источник недоступен, его задания остаются из прошлой загрузки. */
export async function loadJobs() {
  const request = ++jobsRequest
  const [claude, codex, apiJobs] = await Promise.allSettled([
    api<JobsResponse>('/api/jobs?engine=claude'),
    api<JobsResponse>('/api/jobs?engine=codex'),
    api<JobsResponse>('/api/jobs?engine=api'),
  ])
  if (request !== jobsRequest) return
  const prev = get().jobs
  let claudeTasks = prev.filter((j) => (j.engine || 'claude') === 'claude')
  let codexTasks = prev.filter((j) => j.engine === 'codex')
  let apiTasks = prev.filter((j) => j.engine === 'api')
  // во время обновления старый сервер мог ответить заданиями Desktop или не знать про API — такой ответ не годится
  if (claude.status === 'fulfilled' && claude.value.engine === 'claude') claudeTasks = claude.value.tasks
  if (codex.status === 'fulfilled' && codex.value.engine === 'codex') codexTasks = codex.value.tasks
  if (apiJobs.status === 'fulfilled' && apiJobs.value.engine === 'api') apiTasks = apiJobs.value.tasks
  set({ jobsLoaded: true, jobs: [...claudeTasks, ...codexTasks, ...apiTasks].sort((a, b) => (a.created || 0) - (b.created || 0)) })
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
  // API-провайдер удалён — новых чатов без него не создать, возвращаемся к Claude.
  const hasApi = !!defaultAccount.api && accounts.some((a) => a.id === defaultAccount.api && a.engine === 'api')
  const fallback = get().engine === 'api' && !hasApi
  if (fallback) localStorage.setItem('engine', 'claude')
  set({ accounts, defaultAccount, ...(fallback ? { engine: 'claude' as AgentEngine } : {}) })
}

/** Аккаунты с сервера. Ответ старого поколения (выход, другой вход) не применяем. */
export async function refreshAccounts() {
  const epoch = dataEpoch
  const accounts = await api<AccountsState>('/api/accounts')
  if (epoch !== dataEpoch || get().auth !== 'in') return
  applyAccounts(accounts)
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

export function setEngine(e: AgentEngine) {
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

export async function newSession(folder: string | null = null, engine: AgentEngine = get().engine, files: Uploaded[] = [], projectId: string | null = null) {
  const { current, views, defaultAccount } = get()
  if (current && !files.length && isEmptyDraft(current) && views[current]?.engine === engine
    && projectKey(sessionFolder(views[current])) === projectKey(folder) && (views[current].projectId ?? null) === projectId
    && views[current].accounts?.[engine] === defaultAccount[engine]) {
    toggleSidebar(false)
    return
  }
  const { id, cwd, accounts, projectId: createdProject } = await api<{ id: string; cwd: string; accounts: AccountIds; projectId?: string | null }>(
    '/api/sessions', { method: 'POST', json: { cwd: folder, engine, projectId } })
  saveSessionFiles(id, files)
  const project = createdProject ?? projectId
  const draft = { cwd, folder, projectId: project, engine, accounts, title: draftTitle('', !!files.length), updated: Date.now() }
  set({
    drafts: { ...get().drafts, [id]: draft },
    views: { ...get().views, [id]: { sid: id, cwd, folder, projectId: project, accounts, items: [], seq: 0, state: IDLE, prefs: { model: null, mode: engine === 'codex' ? 'acceptEdits' : 'default', effort: null }, loaded: false, engine } },
  })
  select(id)
}

/** Предупреждение перед сменой папки у чата с сообщениями: у Claude нативная сессия начинается заново. */
function folderChangeWarning(sid: string, cwd?: string | null, projectId?: string | null): string | null {
  const s = get()
  const view = s.views[sid]
  if (!view || !view.items.length) return null
  const engines = s.sessions.find((session) => session.id === sid)?.engines || [view.engine || 'claude']
  const sameFolder = cwd === undefined || (cwd || null) === (view.folder ?? null)
  const sameProject = projectId === undefined || (projectId || null) === (view.projectId ?? null)
  if (sameFolder && sameProject) return null
  const parts: string[] = []
  if (engines.includes('claude')) parts.push('Claude начнёт новую нативную сессию в новой папке — история чата перейдёт в неё при следующем сообщении.')
  if (engines.includes('codex')) parts.push('Codex продолжит текущий тред в новой папке.')
  if (engines.includes('api')) parts.push('API-агент продолжит этот чат в новой папке.')
  return `Сменить папку у чата с сообщениями?\n\n${parts.join('\n')}`
}

/** Сменить папку и/или проект чата. У пустого — сразу, у чата с сообщениями — с переносом сессии (после подтверждения). */
export async function setSessionFolder(sid: string, cwd?: string | null, projectId?: string | null) {
  // Смена папки у чата с сообщениями необратимо начинает новую нативную сессию Claude — спрашиваем пользователя.
  const warning = folderChangeWarning(sid, cwd, projectId)
  if (warning && !confirm(warning)) return
  const body: Record<string, unknown> = {}
  if (cwd !== undefined) body.cwd = cwd
  if (projectId !== undefined) body.projectId = projectId
  const snapshot = await api<SessionView & { type: 'snapshot' }>(`/api/sessions/${sid}/folder`, { method: 'PATCH', json: body })
  invalidateCaps()
  handle(snapshot)
  set((s) => ({
    sessions: s.sessions.map((session) => session.id === sid
      ? { ...session, cwd: snapshot.cwd ?? session.cwd, folder: snapshot.folder ?? null, projectId: snapshot.projectId ?? null }
      : session),
  }))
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
  patchView(sid, (v) => ({ items: [...v.items, { kind: 'user', id: `pending:${Date.now()}`, engine: v.engine, text: shown, images: images.length, media: images.map((i) => i.url), pending: true, ...mentions }] }))
  if (!tg && 'Notification' in window && Notification.permission === 'default') Notification.requestPermission()
  return true
}

export const stop = (sid: string) => send({ op: 'stop', sid })

/** Снять сообщение из очереди чата, пока агент ещё не начал его выполнять. */
export function cancelQueued(sid: string, id: string): boolean {
  if (send({ op: 'queue_cancel', sid, id })) return true
  toast('Нет связи с ПК, сообщение не отменено')
  return false
}

/** Прервать текущий ход и отправить это сообщение из очереди первым. */
export function sendQueuedNow(sid: string, id: string): boolean {
  if (send({ op: 'queue_send_now', sid, id })) return true
  toast('Нет связи с ПК, сообщение не отправлено')
  return false
}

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
  if (!token) return // пустой токен разрешения сервер не примет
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
  dropCachedChat(sid) // views и кеш удалённого чата устаревают; черновик остаётся до подтверждения сервера
}

// ---------- проекты ----------
function replaceProject(project: Project) {
  const exists = get().projects.some((item) => item.id === project.id)
  applyProjects(exists
    ? get().projects.map((item) => (item.id === project.id ? project : item))
    : [...get().projects, project])
}

export function openProjectDialog(id: string | null = null, sessionId: string | null = null) {
  set({ projectDialog: { id, sessionId }, sidebar: false })
}

export function closeProjectDialog() {
  set({ projectDialog: null })
}

export async function createProject(name: string, folders: string[]): Promise<Project> {
  const project = await api<Project>('/api/projects', { method: 'POST', json: { name: name.trim() || null, folders } })
  replaceProject(project)
  return project
}

export async function renameProject(id: string, name: string): Promise<Project> {
  const project = await api<Project>(`/api/projects/${id}`, { method: 'PATCH', json: { name } })
  replaceProject(project)
  return project
}

export async function addProjectFolder(id: string, path: string): Promise<Project> {
  const project = await api<Project>(`/api/projects/${id}/folders`, { method: 'POST', json: { path } })
  replaceProject(project)
  return project
}

export async function removeProjectFolder(id: string, path: string): Promise<Project> {
  const project = await api<Project>(`/api/projects/${id}/folders?path=${encodeURIComponent(path)}`, { method: 'DELETE' })
  replaceProject(project)
  return project
}

export async function setProjectPrimary(id: string, path: string): Promise<Project> {
  const project = await api<Project>(`/api/projects/${id}/primary`, { method: 'POST', json: { path } })
  replaceProject(project)
  return project
}

/** Режим оркестратора для новых чатов проекта; null — новые чаты начинают без него. */
export async function setProjectOrchestrator(id: string, orchestrator: Orchestrator | null): Promise<Project> {
  const project = await api<Project>(`/api/projects/${id}/orchestrator`, { method: 'PUT', json: { orchestrator } })
  replaceProject(project)
  return project
}

/** Удалить проект (папки и чаты на диске остаются, чаты становятся обычными с папкой). */
export async function deleteProject(id: string) {
  await api(`/api/projects/${id}`, { method: 'DELETE' })
  applyProjects(get().projects.filter((project) => project.id !== id))
  await refreshSessions()
}

async function setProjectHidden(id: string, hidden: boolean, at?: number): Promise<Project> {
  const project = await api<Project>(`/api/projects/${id}/hidden`, { method: 'POST', json: { hidden, at } })
  replaceProject(project)
  return project
}

/** Убрать проект из левой панели. Папки и чаты на диске остаются; проект можно вернуть из меню аккаунта. */
export async function removeProject(id: string) {
  const project = get().projects.find((item) => item.id === id)
  if (!project) return
  const chats = () => chatSessions(get().sessions, get().jobs, get().jobsLoaded, get().drafts) // без чатов запусков заданий
  if (chats().some((s) => get().running.has(s.id) && (s.projectId === id || project.folders.some((f) => projectKey(f.path) === projectKey(sessionFolder(s)))))) {
    toast('В проекте работает чат — дождитесь окончания ответа')
    return
  }
  await setProjectHidden(id, true)
  // Открытый чат скрытого проекта закрываем, чтобы он не висел без места в списке.
  const current = chats().find((s) => s.id === get().current)
  if (current && current.projectId === id) select(null)
  toast(`«${project.name}» убран из списка`, {
    label: 'Вернуть',
    run: () => {
      setProjectHidden(id, false).catch((e) => toast(e.message))
    },
  })
}

/** Вернуть скрытый проект в панель. */
export async function restoreProject(id: string) {
  const project = await setProjectHidden(id, false)
  toast(`«${project.name}» снова в списке`)
}

/** Картинка в просмотрщике. local — путь на ПК (грузится через /api/file), path — что скачивать. */
export type LightboxImage = { src: string; local?: boolean; name?: string; path?: string }
export const openLightbox = (src: string) => set({ lightbox: { images: [{ src }], index: 0 } })
/** Несколько картинок: листаются в просмотрщике, открывается index. */
export const openGallery = (images: LightboxImage[], index = 0) =>
  set({ lightbox: images.length ? { images, index: Math.min(Math.max(0, index), images.length - 1) } : null })
export const closeLightbox = () => set({ lightbox: null })

export const toggleSidebar = (v?: boolean) => set({ sidebar: v ?? !get().sidebar, toolDrawer: false })
export const toggleToolDrawer = (open: boolean) => set({ toolDrawer: open, sidebar: false })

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
