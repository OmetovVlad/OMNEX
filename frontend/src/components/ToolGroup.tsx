import { ChevronRight } from '../lib/icons'
import { useId, useState } from 'react'
import { plural } from '../lib/format'
import type { GroupStep } from '../lib/chat-items'
import { Markdown } from './Markdown'
import { StatusDot, ToolCard } from './ToolCard'

// Блок хронологии: вызовы инструментов и размышления между видимыми ответами.
export function ToolGroup({ items, cwd, waiting, running }: { items: GroupStep[]; cwd: string | null; waiting: Set<string>; running: boolean }) {
  const [open, setOpen] = useState(false)
  const panelId = useId()
  const tools = items.filter(item => item.kind === 'tool')
  const hasThinking = tools.length < items.length
  const errors = tools.filter(item => item.result?.is_error).length
  const pending = tools.some(item => !item.result)
  const needsPermission = tools.some(item => waiting.has(item.id))
  const last = items.at(-1)
  const thinkingNow = running && last?.kind === 'thinking' && !!last.streaming
  const active = running && (pending || thinkingNow)
  const state = needsPermission ? 'wait' : active ? 'run' : errors ? 'err' : pending ? 'wait' : 'ok'
  return (
    <div data-tool-group>
      <button
        type="button"
        aria-expanded={open}
        aria-controls={panelId}
        className="flex min-h-9 max-w-full items-center gap-2 rounded-md px-1 text-left text-[13px] text-muted hover:bg-surface2 hover:text-fg focus-visible:outline-2 focus-visible:outline-accent"
        onClick={() => setOpen(value => !value)}
      >
        <ChevronRight size={14} aria-hidden="true" className={`shrink-0 transition-transform motion-reduce:transition-none ${open ? 'rotate-90' : ''}`} />
        <StatusDot state={state} />
        <span className="min-w-0">
          {thinkingNow && !needsPermission
            ? <span className="shimmer">Размышляю…</span>
            : <>{active ? 'Выполняю действия' : 'Действия'} · {tools.length}</>}
          {needsPermission && <span className="text-warn"> · требуется разрешение</span>}
          {errors > 0 && <span className="text-bad"> · {errors} {plural(errors, 'ошибка', 'ошибки', 'ошибок')}</span>}
          {pending && !running && !needsPermission && <span className="text-faint"> · не завершены</span>}
          {hasThinking && <span className="text-faint"> · размышления</span>}
        </span>
      </button>
      <div
        id={panelId}
        hidden={!open}
        role="region"
        aria-label="Подробности действий"
        tabIndex={0}
        className="mt-1 max-h-[min(36rem,65dvh)] space-y-3 overflow-auto overscroll-x-contain border-l border-line py-2 pr-2 pl-3 focus-visible:outline-2 focus-visible:outline-accent"
      >
        {open && items.map(item => item.kind === 'tool'
          ? <ToolCard key={item.id} item={item} cwd={cwd} waiting={waiting.has(item.id)} />
          : (
            <div key={item.id} className="text-sm text-muted">
              <div className="mb-1 text-[11px] text-faint">{item.streaming ? 'Размышляю…' : 'Размышления'}</div>
              <Markdown text={item.text} />
            </div>
          ))}
      </div>
    </div>
  )
}
