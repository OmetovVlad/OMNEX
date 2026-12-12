import { create } from 'zustand'
import { api } from '../api'
import type { Run, RunSummary, Scenario, ScenarioRoute, ScenariosResponse, Template, WaitAction } from './types'

type State = {
  scenarios: Scenario[]
  templates: Template[]
  runs: RunSummary[]
  loaded: boolean
  error: string | null
  route: ScenarioRoute
  run: Run | null // открытый прогон целиком
  runError: string | null
}

export const useScenarios = create<State>(() => ({
  scenarios: [],
  templates: [],
  runs: [],
  loaded: false,
  error: null,
  route: { view: 'list' },
  run: null,
  runError: null,
}))

const set = useScenarios.setState
const get = useScenarios.getState

export const FINISHED = new Set(['done', 'failed', 'cancelled', 'skipped'])
export const needsUser = (r: Pick<RunSummary, 'status' | 'wait'>) => r.status === 'waiting' && !!r.wait?.user
export const isActive = (r: Pick<RunSummary, 'status'>) => !FINISHED.has(r.status)

/** Сколько прогонов ждут пользователя — для счётчика в меню. */
export const useWaitingCount = () => useScenarios((s) => s.runs.filter(needsUser).length)
export const useAnyRunning = () => useScenarios((s) => s.runs.some((r) => r.status === 'running'))

let listRequest = 0
export async function loadScenarios() {
  const request = ++listRequest
  try {
    const data = await api<ScenariosResponse>('/api/scenarios')
    if (request !== listRequest) return
    set({
      scenarios: data.scenarios || [],
      templates: data.templates || [],
      runs: sortRuns(data.runs || []),
      loaded: true,
      error: null,
    })
  } catch (e: any) {
    if (request === listRequest) set({ loaded: true, error: e?.status === 404 ? 'Сервер OMNEX ещё не поддерживает сценарии — обновите и перезапустите его.' : e.message })
  }
}

const sortRuns = (runs: RunSummary[]) => [...runs].sort((a, b) => (b.updated || b.created || 0) - (a.updated || a.created || 0))

let runRequest = 0
export async function loadRun(id: string) {
  const request = ++runRequest
  try {
    const run = await api<Run>(`/api/scenarios/runs/${encodeURIComponent(id)}`)
    if (request !== runRequest || !sameRun(id)) return
    set({ run, runError: null })
    upsertSummary(summarize(run))
  } catch (e: any) {
    if (request === runRequest && sameRun(id)) set({ runError: e.status === 404 ? 'Прогон не найден — возможно, он удалён.' : e.message })
  }
}

const sameRun = (id: string) => {
  const r = get().route
  return r.view === 'run' && r.id === id
}

function summarize(run: Run): RunSummary {
  const { events: _events, steps, ...rest } = run
  return { ...rest, steps: steps.map(({ step, title, status, outcome }) => ({ step, title, status, outcome })) }
}

function upsertSummary(run: RunSummary) {
  const runs = get().runs
  const i = runs.findIndex((r) => r.id === run.id)
  const next = i < 0 ? [run, ...runs] : runs.map((r, k) => (k === i ? { ...r, ...run } : r))
  set({ runs: sortRuns(next) })
}

export function setScenarioRoute(route: ScenarioRoute) {
  const prev = get().route
  const changedRun = route.view !== 'run' || prev.view !== 'run' || prev.id !== route.id
  set({ route, ...(changedRun ? { run: null, runError: null } : {}) })
  if (route.view === 'run') loadRun(route.id)
  if (!get().loaded) loadScenarios()
}

export function routeHash(route: ScenarioRoute) {
  if (route.view === 'run') return `#/scenarios/run/${route.id}`
  if (route.view === 'edit') return `#/scenarios/edit/${route.id}`
  return '#/scenarios'
}

export function parseScenarioHash(hash: string): ScenarioRoute | null {
  if (!hash.startsWith('#/scenarios')) return null
  const m = hash.match(/^#\/scenarios\/(run|edit)\/([\w.-]+)/)
  if (m) return { view: m[1] as 'run' | 'edit', id: m[2] }
  return { view: 'list' }
}

// ---------- действия ----------
export async function runAction(id: string, action: WaitAction, text?: string) {
  const run = await api<Run>(`/api/scenarios/runs/${encodeURIComponent(id)}/action`, { method: 'POST', json: { action, ...(text !== undefined ? { text } : {}) } })
  if (run && typeof run === 'object' && 'id' in run) {
    if (sameRun(id)) set({ run })
    upsertSummary(summarize(run))
  } else if (sameRun(id)) loadRun(id)
  return run
}

export async function deleteRun(id: string) {
  await api(`/api/scenarios/runs/${encodeURIComponent(id)}`, { method: 'DELETE' })
  set({ runs: get().runs.filter((r) => r.id !== id) })
}

export async function startScenario(id: string, body: { issue?: string; text?: string }) {
  const res = await api<{ run: string }>(`/api/scenarios/${encodeURIComponent(id)}/start`, { method: 'POST', json: body })
  loadScenarios()
  return res.run
}

export async function createScenario(body: { template: string } | { scenario: Partial<Scenario> }) {
  const scenario = await api<Scenario>('/api/scenarios', { method: 'POST', json: body })
  set({ scenarios: [...get().scenarios.filter((s) => s.id !== scenario.id), scenario] })
  return scenario
}

export async function saveScenario(scenario: Scenario) {
  const saved = await api<Scenario>(`/api/scenarios/${encodeURIComponent(scenario.id)}`, { method: 'PUT', json: scenario })
  set({ scenarios: get().scenarios.map((s) => (s.id === saved.id ? saved : s)) })
  return saved
}

export async function setScenarioEnabled(scenario: Scenario, enabled: boolean) {
  // Переключатель срабатывает сразу, а при ошибке возвращается назад.
  set({ scenarios: get().scenarios.map((s) => (s.id === scenario.id ? { ...s, enabled } : s)) })
  try {
    return await saveScenario({ ...scenario, enabled })
  } catch (e) {
    set({ scenarios: get().scenarios.map((s) => (s.id === scenario.id ? { ...s, enabled: scenario.enabled } : s)) })
    throw e
  }
}

export async function deleteScenario(id: string) {
  await api(`/api/scenarios/${encodeURIComponent(id)}`, { method: 'DELETE' })
  set({ scenarios: get().scenarios.filter((s) => s.id !== id) })
  loadScenarios()
}

// ---------- WebSocket ----------
let reloadTimer: number | undefined
let runTimer: number | undefined

/** Сообщения сервера о сценариях; true — сообщение обработано. */
export function handleScenariosMessage(m: any): boolean {
  if (m?.type === 'scenarios_changed') {
    clearTimeout(reloadTimer)
    reloadTimer = window.setTimeout(loadScenarios, 150)
    return true
  }
  if (m?.type === 'scenario_run' && m.run && typeof m.run.id === 'string') {
    upsertSummary(m.run as RunSummary)
    const r = get().route
    if (r.view === 'run' && r.id === m.run.id) {
      clearTimeout(runTimer)
      runTimer = window.setTimeout(() => loadRun(m.run.id), 200)
    }
    return true
  }
  return false
}
