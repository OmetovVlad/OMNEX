import { useId, useLayoutEffect, useRef, useState } from 'react'
import type { ScheduledRun } from '../lib/chat-items'
import { plural } from '../lib/format'
import { ChevronRight, Clock } from '../lib/icons'
import { ItemView } from './Items'
import { ToolGroup } from './ToolGroup'

type ChatProps = { sid: string; cwd: string | null; waiting: Set<string> }

const day = new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'long', year: 'numeric' })
const time = new Intl.DateTimeFormat('ru-RU', { hour: '2-digit', minute: '2-digit' })

function Check({ run, number, previous, ...chat }: ChatProps & { run: ScheduledRun; number: number; previous?: number }) {
  const [open, setOpen] = useState(false)
  const panel = useId()
  const row = useRef<HTMLDivElement>(null)
  const { prompt, steps, answer, result } = run
  const at = answer.timestamp
  const newDay = at && (!previous || day.format(at) !== day.format(previous))
  // Раскрытие последней проверки или её действий может не изменить высоту
  // самой ленты. Прокручиваем только список проверок, сохраняя заголовок.
  useLayoutEffect(() => {
    const el = row.current
    const list = el?.parentElement
    if (!open || !el || !list) return
    const observer = new ResizeObserver(() => {
      const { top, bottom } = el.getBoundingClientRect()
      const frame = list.getBoundingClientRect()
      if (top >= frame.top && top < frame.bottom && bottom > frame.bottom) {
        list.scrollTop += Math.min(top - frame.top, bottom - frame.bottom)
      }
    })
    observer.observe(el)
    return () => observer.disconnect()
  }, [open])
  return (
    <div ref={row}>
      {newDay && <div className="px-2 pt-2 pb-1 text-xs text-faint">{day.format(at)}</div>}
      <button
        type="button" aria-expanded={open} aria-controls={panel}
        className="flex min-h-9 items-center gap-2 rounded-md px-2 text-[13px] text-muted tabular-nums hover:bg-surface2 hover:text-fg"
        onClick={() => setOpen(!open)}
      >
        <Clock size={13} aria-hidden="true" />
        {at ? time.format(at) : `Проверка ${number}`}
        <ChevronRight size={13} aria-hidden="true" className={open ? 'rotate-90' : ''} />
      </button>
      <div id={panel} hidden={!open} className="space-y-2 py-2 pr-2 pl-4">
        {open && <>
          {prompt && <ItemView item={prompt} {...chat} />}
          {steps.some(step => step.kind === 'tool')
            ? <ToolGroup items={steps} cwd={chat.cwd} waiting={chat.waiting} running={false} />
            : steps.map(step => <ItemView key={step.id} item={step} {...chat} />)}
          {answer.text ? <ItemView item={answer} {...chat} /> : <div className="text-sm text-muted">Нет обновлений</div>}
          {result && <ItemView item={result} {...chat} />}
        </>}
      </div>
    </div>
  )
}

export function ScheduledChecks({ runs, ...chat }: ChatProps & { runs: ScheduledRun[] }) {
  const [open, setOpen] = useState(false)
  const panel = useId()
  return (
    <div>
      <button
        type="button" aria-expanded={open} aria-controls={panel}
        className="flex min-h-9 max-w-full items-center gap-2 rounded-md px-1 text-left text-[13px] text-muted hover:bg-surface2 hover:text-fg"
        onClick={() => setOpen(!open)}
      >
        <Clock size={14} aria-hidden="true" className="shrink-0" />
        <span>{runs.length} {plural(runs.length, 'запуск', 'запуска', 'запусков')} · Нет обновлений</span>
        <ChevronRight size={14} aria-hidden="true" className={`shrink-0 transition-transform motion-reduce:transition-none ${open ? 'rotate-90' : ''}`} />
      </button>
      <div
        id={panel} hidden={!open} role="region" aria-label="Проверки по расписанию"
        className="ml-2.5 max-h-[min(40rem,55dvh)] overflow-auto border-l border-line pl-2"
      >
        {open && runs.map((run, i) => (
          <Check key={run.answer.id} run={run} number={i + 1} previous={runs[i - 1]?.answer.timestamp} {...chat} />
        ))}
      </div>
    </div>
  )
}
