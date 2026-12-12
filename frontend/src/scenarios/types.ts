/** Сценарии: формат по контракту backend/SCENARIOS.md. Время — секунды Unix. */

export type StepType = 'agent' | 'command' | 'approval' | 'git' | 'linear' | 'wait_ci' | 'wait_reply' | 'notify'

export type Step = {
  id: string
  type: StepType
  title: string
  when: string
  max_visits: number
  on: Record<string, string>
  config: Record<string, any>
}

export type LinearTrigger = {
  kind: 'linear_issues' | 'linear_comments'
  team: string
  states: string[]
  labels: string[]
  assignee: 'me' | 'any'
  interval: number
  hours: null | { days: number[]; from: string; to: string }
}

export type Stand = { command: string; port: number; url: string; env: Record<string, string>; startup_timeout: number }

export type Workspace = { copy_files: string[]; link_dirs: string[]; install: string; env: Record<string, string> }

export type Scenario = {
  id: string
  name: string
  description: string
  template?: string | null
  enabled: boolean
  project: {
    cwd: string
    base_branch: string
    remote: string
    protected_branches: string[]
    workspace: Workspace
  }
  stand: Stand | null
  trigger: LinearTrigger | null
  limits: { max_parallel: number; max_queue: number }
  agent_defaults: { account: string | null; model: string; effort: string }
  steps: Step[]
  created: number
  updated: number
  /** Только чтение: состояние опроса триггера и счётчики прогонов. */
  status?: ScenarioStatus
}

export type ScenarioStatus = { last_poll: number | null; next_poll: number | null; error: string | null; active: number; waiting: number }

export type Template = { id: string; name: string; description: string }

export type RunStatus = 'queued' | 'running' | 'waiting' | 'done' | 'failed' | 'cancelled' | 'skipped'

export type WaitAction = 'approve' | 'rework' | 'answer' | 'retry' | 'skip' | 'cancel' | 'more' | 'stand_start' | 'stand_stop'

export type Wait = {
  kind: 'approval' | 'ask' | 'permission' | 'port' | 'limits' | 'ci' | 'reply' | 'queue' | 'visits' | string
  step: string
  title: string
  text: string
  user: boolean
  actions: WaitAction[]
  edit?: string | null
  sid?: string | null
  until?: number | null
  since: number
}

export type StepStatus = 'running' | 'waiting' | 'done' | 'failed' | 'skipped'

export type StepRun = {
  key: string
  step: string
  type: StepType
  title: string
  visit: number
  status: StepStatus
  outcome: string | null
  started: number
  ended: number | null
  sid: string | null
  engine?: string | null
  output: string
  data: Record<string, any>
  tokens: number
}

export type RunIssue = {
  id: string
  identifier: string
  title: string
  url: string
  state?: string
  labels?: string[]
}

export type RunEvent = { at: number; level: 'info' | 'warn' | 'error'; text: string }

export type Run = {
  id: string
  scenario: string
  scenario_name: string
  status: RunStatus
  title: string
  issue: RunIssue | null
  trigger: { kind: 'manual' | 'linear_issues' | 'linear_comments' | string; [k: string]: unknown }
  created: number
  started: number | null
  ended: number | null
  updated: number
  current: string | null
  branch: string | null
  workspace: string | null
  base_sha: string | null
  wait: Wait | null
  steps: StepRun[]
  events: RunEvent[]
  stand: null | { status: 'starting' | 'running' | 'stopped' | 'failed' | string; url?: string | null; pid?: number | null }
  usage: { tokens: number }
  attention: boolean
  input?: { text: string } | null
  viewer?: unknown
}

export type RunSummaryStep = Pick<StepRun, 'step' | 'title' | 'status' | 'outcome'>
export type RunSummary = Omit<Run, 'events' | 'steps'> & { steps: RunSummaryStep[]; events?: RunEvent[] }

export type ScenariosResponse = { scenarios: Scenario[]; templates: Template[]; runs: RunSummary[]; waiting: number }

export type RunDiff = {
  base: string | null
  head: string | null
  files: { path: string; added: number; removed: number }[]
  patch: string
  truncated: boolean
}

export type LinearInfo = { ok: boolean; viewer?: { id?: string; name?: string } | null; teams?: { key: string; name: string }[]; error?: string }
export type LinearTeam = { states: { name: string; type: string }[]; labels: string[] }

export type ScenarioRoute = { view: 'list' } | { view: 'run'; id: string } | { view: 'edit'; id: string }
