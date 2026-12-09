import { ChevronRight } from '../lib/icons'
import { useId, useState } from 'react'
import { plural } from '../lib/format'
import type { Item } from '../types'
import { StatusDot, ToolCard } from './ToolCard'

type Tool = Extract<Item, { kind: 'tool' }>

export function ToolGroup({ items, cwd, waiting, running }: { items: Tool[]; cwd: string | null; waiting: Set<string>; running: boolean }) {
  const [open, setOpen] = useState(false)
  const panelId = useId()
  const errors = items.filter(item => item.result?.is_error).length
  const pending = items.some(item => !item.result)
  const needsPermission = items.some(item => waiting.has(item.id))
  const active = running && pending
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
          {active ? 'Выполняю действия' : 'Действия'} · {items.length}
          {needsPermission && <span className="text-warn"> · требуется разрешение</span>}
          {errors > 0 && <span className="text-bad"> · {errors} {plural(errors, 'ошибка', 'ошибки', 'ошибок')}</span>}
          {pending && !running && !needsPermission && <span className="text-faint"> · не завершены</span>}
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
        {open && items.map(item => <ToolCard key={item.id} item={item} cwd={cwd} waiting={waiting.has(item.id)} />)}
      </div>
    </div>
  )
}
