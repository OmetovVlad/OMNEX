export type ToolResult = { text: string; is_error: boolean }

export type Item = { engine?: AgentEngine; model?: string | null; cancelled?: boolean; turnId?: string } & (
  | { kind: 'user'; id: string; text: string; images: number; media?: string[]; pending?: boolean; queued?: boolean; skillMentions?: string[] }
  | { kind: 'text'; id: string; text: string; streaming?: boolean; timestamp?: number }
  | { kind: 'thinking'; id: string; text: string; streaming?: boolean }
  | { kind: 'tool'; id: string; name: string; input: Record<string, any>; result: ToolResult | null; streaming?: boolean }
  | {
      kind: 'permission'; id: string; token: string; tool: string; input: Record<string, any>
      tool_use_id: string | null; title: string | null; reason: string | null; description: string | null
      can_always: boolean; state: 'pending' | 'allowed' | 'always' | 'denied'
      /** Запрос от субагента (id субагента Claude). */
      agent_id?: string | null
    }
  | {
      kind: 'result'; id: string; duration_ms: number; num_turns: number; is_error: boolean
      usage: Record<string, any> | null; subtype: string; errors: string[] | null
    }
  | { kind: 'note'; id: string; text: string }
  | { kind: 'error'; id: string; text: string }
)

export type ContextUsage = {
  input_tokens: number; cached_input_tokens: number; output_tokens: number
  reasoning_output_tokens?: number; total_tokens: number
}
export type RunState = {
  running: boolean; queued: number; model: string | null; started: number | null
  context?: number | null; compacting?: boolean; context_window?: number | null
  context_usage?: ContextUsage | null; context_model?: string | null
}
/** Чат остановлен лимитом подписки и продолжится сам, until — в секундах. */
export type LimitWait = { until: number; engine: Engine; account: string }
/** Режим оркестратора: всё, кроме on, — про исполнителей; ведёт работу модель чата. account: null — аккаунт чата или движка по умолчанию. */
export type Orchestrator = { on: boolean; engine: AgentEngine; account: string | null; model: string; effort: string | null }
export type Prefs = { model: string | null; mode: string; effort: string | null; orchestrator?: Orchestrator }

export type SessionInfo = {
  unsent?: boolean // черновик с набранным сообщением или вложениями в этой вкладке
  folder?: string | null
  /** Проект чата (data/projects.json); null — чат без проекта. */
  projectId?: string | null
  unified?: boolean; engines?: AgentEngine[]
  id: string; title: string; cwd: string; updated: number; created: number | null
  branch: string | null; running: boolean; profile?: string | null; accounts?: AccountIds; engine?: AgentEngine
  has_subagents?: boolean
  /** Чат запуска задания: показывается внутри задания, а не в общем списке. */
  job?: JobLink | null
  /** Сессия шага сценария: показывается в разделе «Сценарии», а не в общем списке. */
  scenario?: { run: string; name: string } | null
}

export type JobLink = { id: string; engine: AgentEngine; name: string }

export type Engine = 'claude' | 'codex'
/** Агент чата: CLI-движки и сторонние API-провайдеры. */
export type AgentEngine = Engine | 'api'

export type AccountIds = Record<AgentEngine, string | null>
export type AccountInfo = {
  id: string; engine: AgentEngine; name: string; email: string | null
  /** Только у API-провайдеров. */
  base_url?: string | null; models?: ModelInfo[]; only_manual_models?: boolean
  kind: 'system' | 'managed' | 'token' | 'api'; status: 'ok' | 'logged_out' | 'expired' | 'error'; isDefault: boolean
}
export type AccountsState = { accounts: AccountInfo[]; defaultAccount: AccountIds }
export type AccountLogin = {
  id: string; state: 'starting' | 'waiting_user' | 'success' | 'error'
  url: string | null; code: string | null; needsCode: boolean; message: string | null
  attempt: number; revision: number
}

export type Schedule =
  | { kind: 'daily'; time: string }
  | { kind: 'weekly'; time: string; days: number[] }
  | { kind: 'hours'; every: number; minute: number }
  | { kind: 'minutes'; every: number }
  | { kind: 'cron'; expr: string }
  | { kind: 'once'; at: string }

export type JobRun = { at: number; sid: string | null; title: string | null; status: string
  process_status?: string; task_status?: string; task_result?: { outcome: string; summary: string } | null
  browser_wait?: { position: number; reason: string } | null
  retry_attempt?: number; retry_state?: string; retry_at?: number }

/** Задание по расписанию, которое выполняет сервер WebApp через CLI агента или API-провайдера. */
export type Job = {
  engine?: AgentEngine
  id: string; name: string; prompt: string; description: string; cwd: string; schedule: Schedule; enabled: boolean
  mode: string; model: string | null; next_run: number | null; last_run: number | null; created: number
  account?: string | null
  runs: JobRun[]; describe: string
  retry_policy?: { delays_seconds: number[]; utc_offset_minutes: number; cutoff_hour: number }
  retry?: { at: number; attempt: number } | null
}

export type ProjectFolder = { path: string; primary: boolean }
/** Проект с одной или несколькими папками (data/projects.json). Файлы на диске не удаляются. */
export type Project = {
  id: string; name: string; folders: ProjectFolder[]
  hidden: boolean; hiddenAt: number | null; createdAt: number; updatedAt: number
  /** С какими настройками режима оркестратора начинаются новые чаты проекта. */
  orchestrator?: Orchestrator | null
}
/** Папка из PROJECT_ROOTS и её подпапки — подсказки в выборе папки (старый плоский скан). */
export type KnownFolder = { path: string; name: string; root: boolean }
/** Скрытая папка для старой проверки «чат убран из панели»: path null — группа «Без папки», at — момент скрытия (мс). */
export type HiddenProject = { path: string | null; at: number }
export type ModelInfo = { value: string; displayName: string; description?: string; resolvedModel?: string; supportedEffortLevels?: string[]; vision?: boolean | null; context?: number | null; manual?: boolean }
export type Meta = { models: ModelInfo[]; codex_models?: ModelInfo[]; codex_modes?: string[]; efforts: string[]; modes: string[]; default_model: string | null; default_mode: string; roots: string[]; supports_delegation?: boolean; host?: string; terminal?: boolean; terminal_telegram?: boolean }

export type SessionView = {
  folder?: string | null
  projectId?: string | null
  unified?: boolean
  accounts?: AccountIds
  sid: string
  cwd: string | null
  items: Item[]
  seq: number
  state: RunState
  prefs: Prefs
  loaded: boolean
  engine?: AgentEngine
}

export type Command = { name: string; description: string; argumentHint: string; builtin: boolean; aliases: string[] }
export type Caps = {
  engine?: AgentEngine
  supports_compact?: boolean
  supports_agents?: boolean
  commands: Command[]
  agents: { name: string; description: string }[]
  mcp: { name: string; status: string; error: string | null; transport: string; source: string; scope: string; tools: number }[]
  context: { categories: { id: string; name: string; tokens: number; kind: string }[]; total: number | null; max: number | null; percentage: number | null }
  output_style: string | null
}

/** Комнаты «Офиса агентов». Порядок совпадает с картой и бэкендом (activity.py). */
export type OfficeZone = 'lounge' | 'desk' | 'library' | 'terminal' | 'web' | 'workshop' | 'meeting' | 'reception'
export type OfficePhase = 'idle' | 'thinking' | 'writing' | 'tool' | 'waiting' | 'done' | 'error'
export type OfficeSubagent = {
  id: string; type: string; action: string; zone: OfficeZone; detail: string; updated: number
  kind?: 'agent' | 'shell' | 'cron'; status?: string; description?: string
}
export type OfficeQuota = { key: string; name: string | null; delta: number | null; used: number }
export type OfficeAgent = {
  sid: string; engine: AgentEngine; account: string | null; model: string | null
  running: boolean; phase: OfficePhase; zone: OfficeZone; action: string; detail: string
  since: number; updated: number; turnStarted: number | null; turnTools: number
  subagents: OfficeSubagent[]
  result: { duration_ms: number | null; usage: Record<string, number | null> | null; is_error: boolean } | null
  quota: OfficeQuota[]
}
export type OfficeEvent = {
  id: number; at: number; sid: string; engine: AgentEngine; account: string | null
  text: string; kind: 'start' | 'tool' | 'sub' | 'waiting' | 'done' | 'error' | 'info'; zone: OfficeZone; sub?: string
}

/** Исполнитель сессии (backend/app/agents.py): субагент, фоновая команда или пробуждение. */
export type AgentNodeStatus = 'pending' | 'running' | 'waiting' | 'completed' | 'failed' | 'stopped' | 'scheduled'
export type AgentNode = {
  id: string; sid: string; engine: AgentEngine; kind: 'agent' | 'shell' | 'cron'
  parent: string | null; tool_use_id: string | null; task_id: string | null; agent_id: string | null
  name: string; role: string | null; description: string; prompt: string | null; model: string | null
  status: AgentNodeStatus; background: boolean; started: number | null; ended: number | null
  usage: { total_tokens?: number | null; tool_uses?: number | null; duration_ms?: number | null } | null
  action: string; zone: OfficeZone; detail: string; summary: string | null
  can_stop: boolean; due: number | null; depth: number; items: number
  source?: 'delegation' | 'team' | null; account_name?: string | null; patch_path?: string | null
}
