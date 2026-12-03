import { relPath } from './format'

export function toolName(name: string): string {
  const m = name.match(/^mcp__(.+?)__(.+)$/)
  if (m) return `${m[1].replace(/^claude_ai_/, '')} · ${m[2]}`
  return name
}

function firstLine(s: unknown, max = 120): string {
  const str = String(s ?? '')
  const line = str.split('\n')[0]
  const cut = line.length > max ? line.slice(0, max) + '…' : line
  return str.includes('\n') ? cut + ' …' : cut
}

/** Краткое описание вызова — то, что Claude Code пишет в скобках: Bash(git status). */
export function toolSummary(name: string, input: Record<string, any>, cwd: string | null): string {
  if (!input) return ''
  switch (name) {
    case 'Shell':
    case 'Bash':
    case 'PowerShell':
      return firstLine(input.command)
    case 'Read':
    case 'Write':
    case 'Edit':
    case 'MultiEdit':
      return relPath(input.file_path || '', cwd)
    case 'NotebookEdit':
      return relPath(input.notebook_path || '', cwd)
    case 'Grep':
      return `"${firstLine(input.pattern, 60)}"` + (input.path ? ` в ${relPath(input.path, cwd)}` : '') + (input.glob ? ` · ${input.glob}` : '')
    case 'Glob':
      return firstLine(input.pattern) + (input.path ? ` в ${relPath(input.path, cwd)}` : '')
    case 'WebFetch':
      return firstLine(input.url)
    case 'WebSearch':
      return firstLine(input.query)
    case 'Task':
    case 'Agent':
      return firstLine(input.description || input.prompt)
    case 'TodoWrite':
      return ''
    case 'Skill':
      return input.skill || ''
    case 'AskUserQuestion':
      return firstLine(input.questions?.[0]?.question)
    case 'ExitPlanMode':
      return ''
    default: {
      const v = Object.values(input).find((x) => typeof x === 'string')
      return v ? firstLine(v, 80) : ''
    }
  }
}

export const EDIT_TOOLS = new Set(['Edit', 'MultiEdit', 'Write', 'NotebookEdit'])
