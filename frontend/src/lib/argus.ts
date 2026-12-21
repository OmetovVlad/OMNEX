import { create } from 'zustand'
import { api } from '../api'

/** Встроенная интеграция с Argus — диспетчером задач Windows. См. backend/app/argus.py. */
export const ARGUS_REPO = 'Ray-lea/Argus'
export const ARGUS_TOOL = 'argus' as const

export type ArgusInstall = {
  mode: 'portable' | 'setup'
  stage: 'prepare' | 'download' | 'setup' | 'done' | 'error'
  progress: number
  version: string | null
  error: string | null
}
export type ArgusStatus = {
  supported: boolean
  reason: string | null
  homepage: string
  enabled: boolean
  mcp: boolean
  autostart: boolean
  app: { path: string; kind: 'installed' | 'portable'; version: string | null } | null
  running: boolean
  install: ArgusInstall | null
}

/** Состояния моста: ok — данные есть; остальное — почему их нет. */
export type ArgusState = 'ok' | 'unsupported' | 'disabled' | 'missing' | 'stopped' | 'access_off' | 'busy' | 'denied'
  | 'outdated' | 'starting' | 'updating' | 'error'
export type ArgusSort = 'cpu' | 'memory' | 'gpu' | 'disk' | 'network'

type Num = number | null | undefined
export type ArgusOverview = {
  uptimeHours?: number
  cpu?: { name?: string; usagePercent?: number; packageCelsius?: Num; clockMHz?: Num; logicalProcessors?: number }
  memory?: { totalMiB?: number; usedMiB?: number; usedPercent?: number }
  disks?: { model?: string; volumes?: string[]; activePercent?: Num; readKiBps?: Num; writeKiBps?: Num }[]
  networkAdapters?: { name?: string; receiveKiBps?: number; sendKiBps?: number }[]
  gpus?: { name?: string; usagePercent?: number; dedicatedUsedMiB?: number; dedicatedTotalMiB?: number; celsius?: Num }[]
  batteries?: { percent?: number; pluggedIn?: boolean }[]
  processes?: { count?: number }
  suspectedLeaks?: { pid: number; name: string; kind: string }[]
}
export type ArgusProgram = {
  name: string; processes?: number; cpuPercent?: number; memoryMiB?: number; gpuPercent?: number
  diskReadKiBps?: Num; diskWriteKiBps?: Num; networkKiBps?: Num
}
export type ArgusProcess = {
  pid: number; name: string; started: string; memoryMiB: number; blocked: string | null
}

export const fetchArgusProcesses = (signal: AbortSignal) =>
  api<ArgusProcess[]>('/api/argus/processes', { signal })

export const stopArgusProcess = ({ pid, name, started }: ArgusProcess) =>
  api<{ stopped: number }>('/api/argus/processes/stop', { method: 'POST', json: { pid, name, started, confirmed: true } })

export type ArgusSnapshot =
  | { state: 'ok'; overview: ArgusOverview; top: { programs?: ArgusProgram[]; note?: string } }
  | { state: Exclude<ArgusState, 'ok'>; message: string }

type Store = { status: ArgusStatus | null; loaded: boolean }
export const useArgus = create<Store>(() => ({ status: null, loaded: false }))

/** Кнопка и панель виджета — только если Omnex на Windows и пользователь включил виджет. */
export const useArgusWidget = () => useArgus((s) => !!s.status?.supported && !!s.status.enabled)

export async function loadArgus() {
  try {
    useArgus.setState({ status: await api<ArgusStatus>('/api/argus'), loaded: true })
  } catch {
    useArgus.setState({ loaded: true })
  }
  return useArgus.getState().status
}

async function apply(request: Promise<ArgusStatus>) {
  const status = await request
  useArgus.setState({ status, loaded: true })
  return status
}

/** Переключатели меняются сразу; если сервер не принял — возвращаются обратно. */
export async function saveArgus(values: Partial<Pick<ArgusStatus, 'enabled' | 'mcp' | 'autostart'>>) {
  const before = useArgus.getState().status
  if (before) useArgus.setState({ status: { ...before, ...values } })
  try {
    return await apply(api<ArgusStatus>('/api/argus', { method: 'PUT', json: values }))
  } catch (e) {
    if (before) useArgus.setState({ status: { ...useArgus.getState().status ?? before, ...Object.fromEntries(Object.keys(values).map((k) => [k, before[k as keyof typeof values]])) } })
    throw e
  }
}

export const installArgus = (mode: ArgusInstall['mode']) =>
  apply(api<ArgusStatus>('/api/argus/install', { method: 'POST', json: { mode } }))

export const launchArgus = (window = false) =>
  apply(api<ArgusStatus>('/api/argus/launch', { method: 'POST', json: { window } }))

export const fetchArgusSnapshot = (sort: ArgusSort, signal?: AbortSignal) =>
  api<ArgusSnapshot>(`/api/argus/snapshot?sort=${sort}`, { signal })

export const fetchArgusRelease = () => api<{ version: string; url: string }>('/api/argus/release')

/** Версии вида 0.9.1: новее ли a, чем b. */
export function newerVersion(a: string | null | undefined, b: string | null | undefined) {
  if (!a || !b) return false
  const parse = (v: string) => v.split(/[.-]/).slice(0, 3).map((x) => Number.parseInt(x, 10) || 0)
  const [x, y] = [parse(a), parse(b)]
  for (let i = 0; i < 3; i++) if ((x[i] ?? 0) !== (y[i] ?? 0)) return (x[i] ?? 0) > (y[i] ?? 0)
  return false
}
