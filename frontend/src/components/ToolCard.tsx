import { Check, Circle, CircleDot, ChevronRight, FolderOpen } from '../lib/icons'
import { openFiles, useStore } from '../store'
import { useAgents } from '../agents'
import { memo, useId, useState } from 'react'
import { lineCount, plural, relPath } from '../lib/format'
import { toolName, toolSummary } from '../lib/tools'
import { ASSIGN_TOOLS, assignCards } from '../lib/team-tools'
import type { Item, ToolResult } from '../types'
import { Diff } from './Diff'
import { SubagentCard } from './Subagents'
import { SEND_FILES } from '../lib/sent-files'
import { SentFiles } from './SentFiles'
import { LinkText } from './Links'
import { CopyButton, Markdown } from './Markdown'

type Tool = Extract<Item, { kind: 'tool' }>

export function StatusDot({ state }: { state: 'run' | 'ok' | 'err' | 'wait' }) {
  const cls = { run: 'text-muted blink', ok: 'text-ok', err: 'text-bad', wait: 'text-warn blink' }[state]
  return <span aria-hidden="true" className={`mt-[3px] select-none text-[11px] leading-none ${cls}`}>●</span>
}

function Output({ result, preview = 6, collapse = false, label }: { result: ToolResult; preview?: number; collapse?: boolean; label?: string }) {
  const [open, setOpen] = useState(false)
  const panelId = useId()
  const text = result.text.replace(/\s+$/, '')
  if (!text) return <Gutter><span className="text-faint">(пусто)</span></Gutter>
  const lines = text.split('\n')
  // JSON и минифицированный вывод могут занимать сотни экранов без единого переноса.
  const long = text.length > 600 || lines.length > preview + 1 || lines.some(line => line.length > 240)
  const collapsible = long || (collapse && !result.is_error)
  const size = `${text.length.toLocaleString('ru-RU')} ${plural(text.length, 'символ', 'символа', 'символов')}`
  const summary = label || (open ? 'Свернуть результат' : 'Показать результат')
  const errorPreview = lines[0].slice(0, 240) + (lines.length > 1 || lines[0].length > 240 ? '…' : '')
  return (
    <Gutter>
      <div className={`${result.is_error ? 'text-bad' : 'text-muted'} min-w-0 text-[13px]`}>
        {collapsible ? <>
          {result.is_error && <pre className="whitespace-pre-wrap break-words font-mono text-[12.5px] leading-[1.55]"><LinkText text={errorPreview} strict /></pre>}
          <div className="flex items-center gap-1">
            <button
              type="button"
              aria-expanded={open}
              aria-controls={panelId}
              className="flex min-h-8 min-w-0 items-center gap-1 rounded-sm text-left hover:text-fg focus-visible:outline-2 focus-visible:outline-accent"
              onClick={() => setOpen(value => !value)}
            >
              <ChevronRight size={13} aria-hidden="true" className={`shrink-0 transition-transform motion-reduce:transition-none ${open ? 'rotate-90' : ''}`} />
              <span>{summary}<span className="text-faint"> · {size}</span></span>
            </button>
            {open && <CopyButton text={result.text} className="ml-auto shrink-0" />}
          </div>
          <div
            id={panelId}
            hidden={!open}
            role="region"
            aria-label="Полный результат инструмента"
            tabIndex={0}
            className="max-h-[min(24rem,45dvh)] overflow-auto overscroll-x-contain rounded-md border border-line/60 bg-code p-2 focus-visible:outline-2 focus-visible:outline-accent"
          >
            {open && <pre className="whitespace-pre-wrap break-words font-mono text-[12px] leading-[1.5]"><LinkText text={text} strict /></pre>}
          </div>
        </> : <pre className="overflow-x-auto whitespace-pre-wrap break-words font-mono text-[12.5px] leading-[1.55]"><LinkText text={text} strict /></pre>}
      </div>
    </Gutter>
  )
}

function Gutter({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex gap-2 pl-[3px]">
      <span className="select-none font-mono text-[12.5px] leading-[1.55] text-faint">⎿</span>
      <div className="min-w-0 flex-1">{children}</div>
    </div>
  )
}

function Collapsible({ label, result }: { label: string; result: ToolResult }) {
  return <Output result={result} collapse label={result.is_error ? undefined : label} />
}

export function Todos({ todos }: { todos: { content: string; status: string; activeForm?: string }[] }) {
  return (
    <ul className="space-y-0.5 text-[13.5px]">
      {todos.map((t, i) => (
        <li key={i} className="flex items-start gap-2">
          {t.status === 'completed' ? (
            <Check size={14} className="mt-[3px] shrink-0 text-ok" />
          ) : t.status === 'in_progress' ? (
            <CircleDot size={14} className="mt-[3px] shrink-0 text-accent" />
          ) : (
            <Circle size={14} className="mt-[3px] shrink-0 text-faint" />
          )}
          <span
            className={
              t.status === 'completed' ? 'text-faint line-through' : t.status === 'in_progress' ? 'font-medium text-fg' : 'text-muted'
            }
          >
            <LinkText text={t.content} strict />
          </span>
        </li>
      ))}
    </ul>
  )
}

export function ToolBody({ item, compact = false }: { item: Pick<Tool, 'name' | 'input'> & { result?: ToolResult | null }; compact?: boolean }) {
  const { name, input, result } = item
  const err = result?.is_error ? <Output result={result} /> : null
  switch (name) {
    case 'Edit':
      if (input.old_string === undefined) break
      return (
        <div className="space-y-1">
          <Diff oldText={input.old_string || ''} newText={input.new_string || ''} />
          {err}
        </div>
      )
    case 'MultiEdit':
      return (
        <div className="space-y-1.5">
          {(input.edits || []).map((e: any, i: number) => (
            <Diff key={i} oldText={e.old_string || ''} newText={e.new_string || ''} />
          ))}
          {err}
        </div>
      )
    case 'Write':
      if (input.content === undefined) break
      return (
        <div className="space-y-1">
          <Diff oldText="" newText={input.content || ''} />
          {err}
        </div>
      )
    case 'TodoWrite':
      return <Todos todos={input.todos || []} />
    case 'Read':
      if (!result) break
      return <Collapsible label={`Прочитано ${lineCount(result.text)} ${plural(lineCount(result.text), 'строка', 'строки', 'строк')}`} result={result} />
    case 'Grep':
    case 'Glob': {
      if (!result) break
      const n = result.text.trim() ? lineCount(result.text) : 0
      return <Collapsible label={n ? `Найдено: ${n}` : 'Ничего не найдено'} result={result} />
    }
    case 'Task':
    case 'Agent':
      if (!result) break
      return (
        <Gutter>
          <div className="max-h-80 overflow-auto rounded-md border border-line/60 bg-surface/60 p-3 text-sm">
            <Markdown text={result.text} />
          </div>
        </Gutter>
      )
  }
  if (compact) return null
  if (!result) return null
  return <Output result={result} collapse={name.startsWith('mcp__')} preview={name === 'Shell' || name === 'Bash' || name === 'PowerShell' ? 8 : 4} />
}

export const ToolCard = memo(function ToolCard({ item, cwd, waiting }: { item: Tool; cwd: string | null; waiting: boolean }) {
  if (item.name === 'Agent' || item.name === 'Task') return <SubagentCard item={item} />
  if (item.name === SEND_FILES) return <SentFiles item={item} />
  if (ASSIGN_TOOLS.has(item.name)) return <AssignCard item={item} cwd={cwd} waiting={waiting} />
  return <PlainToolCard item={item} cwd={cwd} waiting={waiting} />
})

/** Поручения оркестратора: по карточке субагента на каждое, с живым узлом исполнителя. */
function AssignCard({ item, cwd, waiting }: { item: Tool; cwd: string | null; waiting: boolean }) {
  const sid = useStore((s) => s.current)
  const nodes = useAgents((s) => (sid ? s.nodes[sid] : undefined))
  const cards = waiting ? null : assignCards(item, Object.values(nodes || {}))
  if (!cards) return <PlainToolCard item={item} cwd={cwd} waiting={waiting} />
  return (
    <div className="space-y-2">
      {cards.map((card, i) => (
        <SubagentCard key={i} status={card.status} item={{
          id: `${item.id}#${i}`, name: 'Agent', result: card.result,
          input: { thread: card.nodeId, description: card.title, prompt: card.prompt, subagent_type: card.worker },
        }} />
      ))}
    </div>
  )
}

function PlainToolCard({ item, cwd, waiting }: { item: Tool; cwd: string | null; waiting: boolean }) {
  const state = waiting ? 'wait' : !item.result ? 'run' : item.result.is_error ? 'err' : 'ok'
  const summary = toolSummary(item.name, item.input, cwd)
  const fullPath = item.input?.file_path ? relPath(item.input.file_path, cwd) : undefined
  return (
    <div className="group space-y-1">
      <div className="flex items-start gap-2">
        <StatusDot state={state} />
        <div className="min-w-0 font-mono text-[13px] leading-[1.45]">
          <span className="font-semibold text-fg">{toolName(item.name)}</span>
          {summary && (
            <span className="break-all text-muted" title={fullPath}>
              (<LinkText text={summary} strict />)
            </span>
          )}
          {item.name === 'TodoWrite' && <span className="text-muted"> · план</span>}
        </div>
        {/* созданный или изменённый файл можно открыть в проводнике */}
        {(item.name === 'Write' || item.name === 'Edit' || item.name === 'MultiEdit') && item.input?.file_path && item.result && !item.result.is_error && (
          <button
            title="Открыть файл в проводнике"
            onClick={() => openFiles(item.input.file_path)}
            className="ml-auto shrink-0 rounded-sm p-1 text-faint hover:bg-surface2 hover:text-fg"
          >
            <FolderOpen size={14} />
          </button>
        )}
      </div>
      <div className="pl-[18px]">
        <ToolBody item={item} />
      </div>
    </div>
  )
}
