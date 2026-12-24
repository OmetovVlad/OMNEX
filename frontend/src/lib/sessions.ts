import type { AccountInfo, AgentEngine, Engine, HiddenProject, Job, JobLink, Project, SessionInfo } from '../types'
import { baseName, foldPath } from './format'
import type { Draft } from './drafts'

export const ENGINES = ['claude', 'codex'] as const
/** Агенты в выборе чата: API-провайдеры идут последними. */
export const AGENT_ENGINES: AgentEngine[] = ['claude', 'codex', 'api']
export const ENGINE_NAME: Record<AgentEngine, string> = { claude: 'Claude', codex: 'Codex', api: 'API' }
/** Глобальный движок (новые чаты, скиллы, задания) — только CLI. */
export const cliEngine = (engine?: AgentEngine | null): Engine => (engine === 'codex' ? 'codex' : 'claude')
export const accountLabel = (account: AccountInfo) => account.email || account.name

/** Older native sessions only have cwd; unassigned chats have an explicit null folder. */
export function sessionFolder(session?: { cwd: string | null; folder?: string | null }) {
  return session ? (session.folder === undefined ? session.cwd : session.folder) : null
}

export function folderLabel(folder: string | null) {
  return folder ? baseName(folder) : 'Без папки'
}

/** Ключ проекта в левой панели: папка (на Windows без учёта регистра); чаты без папки — одна группа. */
export const projectKey = (folder: string | null | undefined) => (folder ? foldPath(folder) : '') || 'no-folder'

/** Основная папка проекта (первая помеченная; если меток нет — первая в списке). */
export function primaryFolder(project: Project): string | null {
  return (project.folders.find((folder) => folder.primary) || project.folders[0])?.path ?? null
}

/** Папки проекта, основная первой. */
export function projectFolders(project: Project): string[] {
  const primary = primaryFolder(project)
  return [...(primary ? [primary] : []), ...project.folders.map((folder) => folder.path).filter((path) => path !== primary)]
}

/** Проект чата по projectId; для старых чатов без projectId — по папке. */
export function projectOfSession(session: Pick<SessionInfo, 'projectId' | 'cwd' | 'folder'> | null | undefined, projects: Project[]) {
  if (!session) return null
  if (session.projectId) return projects.find((project) => project.id === session.projectId) ?? null
  const folder = sessionFolder(session)
  if (!folder) return null
  const key = foldPath(folder)
  return projects.find((project) => project.folders.some((item) => foldPath(item.path) === key)) ?? null
}

/**
 * Скрытые проекты в старом формате «папка → момент скрытия»: чаты, не менявшиеся после скрытия,
 * в панели не показываются, а новые чаты в той же папке появляются как обычно.
 */
export function hiddenFromProjects(projects: Project[]): HiddenProject[] {
  return projects.filter((project) => project.hidden).flatMap((project) =>
    project.folders.map((folder) => ({ path: folder.path, at: project.hiddenAt || 0 })))
}

/**
 * Проверка «чат убран из панели вместе с проектом». Скрыто только то, что не менялось
 * после удаления проекта: новые чаты в той же папке снова видны.
 */
export function removedChecker(hidden: HiddenProject[]) {
  const removedAt = new Map(hidden.map((project) => [projectKey(project.path), project.at]))
  return (session: Pick<SessionInfo, 'cwd' | 'folder' | 'updated'>) => {
    const at = removedAt.get(projectKey(sessionFolder(session)))
    return at !== undefined && (session.updated || 0) <= at
  }
}

/** Чаты, которые показываются в панели и в «недавних» папках. */
export function listedSessions(sessions: SessionInfo[], hidden: HiddenProject[]) {
  if (!hidden.length) return sessions
  const removed = removedChecker(hidden)
  return sessions.filter((session) => !removed(session))
}

export const jobKey = (job: Pick<Job, 'id' | 'engine'> | JobLink) => `${job.engine || 'claude'}:${job.id}`

/**
 * Чаты запусков живут внутри своего задания. Пока задания не загружены, они тоже скрыты,
 * а если задание удалено — возвращаются в общий список, чтобы не потеряться.
 * Чаты шагов сценариев открываются из экрана прогона и в общем списке не показываются.
 */
export function chatSessions(sessions: SessionInfo[], jobs: Job[], jobsLoaded: boolean, drafts: Record<string, Draft> = {}, activeDraft?: string) {
  const ids = new Set(jobs.map(jobKey))
  const chats = sessions.filter((session) => !session.scenario && (!session.job || (jobsLoaded && !ids.has(jobKey(session.job)))))
  // Пустой чат нужен только как активная вкладка. Остальные видны и в панели проектов.
  const local: SessionInfo[] = []
  for (const [id, draft] of Object.entries(drafts)) {
    if (!draft.title && id !== activeDraft) continue
    local.push({
      ...draft, id, title: draft.title || 'Новый чат', unsent: !!draft.title && !draft.sent,
      created: null, branch: null, running: false,
    })
  }
  // Порядок важен для лимита недавних чатов в боковой панели.
  return local.length ? [...local, ...chats].sort((a, b) => b.updated - a.updated) : chats
}

/** The selected account only limits history when its filter is enabled. */
export function visibleSessions(sessions: SessionInfo[], filter: 'all' | 'profile', engine: AgentEngine, account: string | null, current: string | null = null) {
  return sessions.filter((session) => {
    if (filter === 'all' || session.id === current) return true
    const owner = session.engine || 'claude'
    const id = session.accounts?.[engine] ?? (engine === 'claude' ? session.profile : null)
    return (owner === engine || !!session.engines?.includes(engine)) && (id ?? null) === account
  })
}
