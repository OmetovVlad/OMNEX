import { api } from '../api'
import type { Engine } from '../types'

/** Определение агента: субагент Claude Code (Markdown) или роль субагента Codex (TOML). */
export type AgentDef = {
  engine: Engine
  scope: 'user' | 'project'
  name: string
  description: string
  /** Claude — системный промпт (тело файла), Codex — developer_instructions. */
  prompt: string
  path: string
  /** Роль объявлена таблицей [agents.<имя>] в config.toml — правится только вручную. */
  readOnly: boolean
  /** Файл не читается или Codex пропустит роль. */
  error: string | null
  /** Поля frontmatter (Claude) или ключи файла роли (Codex), которые понимает редактор. */
  fields: Record<string, string | boolean | string[]>
  /** Прочие поля — сохраняются при правке как есть. */
  extra: string[]
  source?: 'file' | 'config'
  /** Codex, роль проекта: доверен ли проект (иначе Codex не читает .codex/ проекта). */
  trusted?: boolean
}

export type AllAgentDefs = { user: AgentDef[]; projects: { cwd: string; agents: AgentDef[]; trusted?: boolean }[] }

export type CodexAgentSettings = { enabled: boolean; max_threads: number | null; max_depth: number | null; accounts: number }

export type AgentDefIn = {
  engine: Engine; scope: 'user' | 'project'; cwd: string | null; name: string; description: string; prompt: string
  fields: Record<string, string | boolean | string[]>; original?: string
}

export const listAgentDefs = (engine: Engine, cwd: string | null) =>
  api<AgentDef[]>(`/api/agent-defs?engine=${engine}&cwd=${encodeURIComponent(cwd || '')}`)

export const listAllAgentDefs = (engine: Engine) => api<AllAgentDefs>(`/api/agent-defs/all?engine=${engine}`)

export const saveAgentDef = (body: AgentDefIn) =>
  api<{ name: string; path: string; warnings: string[] }>('/api/agent-defs', { method: 'POST', json: body })

export const deleteAgentDef = (engine: Engine, scope: 'user' | 'project', name: string, cwd: string | null) =>
  api(`/api/agent-defs/${scope}/${encodeURIComponent(name)}?engine=${engine}&cwd=${encodeURIComponent(cwd || '')}`, { method: 'DELETE' })

export const getCodexAgentSettings = () => api<CodexAgentSettings>('/api/agent-defs/codex-settings')

export const saveCodexAgentSettings = (s: Pick<CodexAgentSettings, 'enabled' | 'max_threads' | 'max_depth'>) =>
  api<CodexAgentSettings>('/api/agent-defs/codex-settings', { method: 'POST', json: s })

/**
 * Текст для поля ввода, чтобы поручить задачу конкретному агенту.
 * Claude Code: @-упоминание `@agent-<имя>` вызывает этого субагента.
 * Codex: отдельного синтаксиса нет — роль передаётся в spawn_agent (agent_type), просим словами.
 */
export function agentMention(engine: Engine, name: string) {
  return engine === 'codex' ? `Запусти субагента с ролью ${name}, задача: ` : `@agent-${name} `
}

export const SCOPE_LABEL = { user: 'личный', project: 'проект' } as const

/** Имя агента из названия: транслит, латиница, цифры и дефис. */
export function agentSlug(s: string) {
  const tr: Record<string, string> = { а: 'a', б: 'b', в: 'v', г: 'g', д: 'd', е: 'e', ё: 'e', ж: 'zh', з: 'z', и: 'i', й: 'y', к: 'k', л: 'l', м: 'm', н: 'n', о: 'o', п: 'p', р: 'r', с: 's', т: 't', у: 'u', ф: 'f', х: 'h', ц: 'ts', ч: 'ch', ш: 'sh', щ: 'sch', ъ: '', ы: 'y', ь: '', э: 'e', ю: 'yu', я: 'ya' }
  return [...s.toLowerCase()].map((c) => tr[c] ?? c).join('').replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 63)
}
