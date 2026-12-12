import { useEffect, useState, type ReactNode } from 'react'
import type { RunSummary } from '../../scenarios/types'
import { input, label, parseEnv, parseLines, RUN_STATUS, WAIT_KIND } from '../../scenarios/labels'


export function Toggle({ on, onChange, label: aria }: { on: boolean; onChange: (v: boolean) => void; label?: string }) {
  return (
    <button
      role="switch"
      aria-checked={on}
      aria-label={aria}
      title={aria}
      onClick={(e) => { e.stopPropagation(); onChange(!on) }}
      className={`relative h-5 w-9 shrink-0 rounded-full transition-colors ${on ? 'bg-accent' : 'bg-line'}`}
    >
      <span className={`absolute top-0.5 h-4 w-4 rounded-full bg-white transition-all ${on ? 'left-[18px]' : 'left-0.5'}`} />
    </button>
  )
}


export function RunStatusPill({ run }: { run: Pick<RunSummary, 'status' | 'wait'> }) {
  const user = run.status === 'waiting' && run.wait?.user
  const base = RUN_STATUS[run.status] || { label: run.status, cls: 'border-line text-muted' }
  const text = run.status === 'waiting' ? (user ? 'Ждёт вас' : WAIT_KIND[run.wait?.kind || ''] || base.label) : base.label
  const cls = user ? 'border-warn/50 bg-warn/10 text-warn' : base.cls
  return (
    <span className={`inline-flex shrink-0 items-center gap-1 rounded-full border px-2 py-px text-[11px] ${cls}`}>
      {run.status === 'running' && <span className="spin-star">✻</span>}
      {text}
    </span>
  )
}


/** Список строк: по одной в строке textarea. */
export function LinesField({ value, onChange, placeholder, rows = 2, mono = true }: {
  value: string[]; onChange: (v: string[]) => void; placeholder?: string; rows?: number; mono?: boolean
}) {
  const [text, setText] = useState(value.join('\n'))
  useEffect(() => {
    if (parseLines(text).join('\n') !== value.join('\n')) setText(value.join('\n'))
    // eslint-disable-next-line react-hooks/exhaustive-deps -- внешнее значение синхронизируется только при расхождении
  }, [value])
  return (
    <textarea
      rows={rows}
      className={`${input} resize-y ${mono ? 'font-mono text-[12.5px]' : ''}`}
      placeholder={placeholder}
      value={text}
      onChange={(e) => { setText(e.target.value); onChange(parseLines(e.target.value)) }}
    />
  )
}


/** Переменные окружения: KEY=value по одной в строке. */
export function EnvField({ value, onChange, placeholder }: { value: Record<string, string>; onChange: (v: Record<string, string>) => void; placeholder?: string }) {
  const toText = (v: Record<string, string>) => Object.entries(v).map(([k, x]) => `${k}=${x}`).join('\n')
  const [text, setText] = useState(toText(value))
  useEffect(() => {
    if (toText(parseEnv(text)) !== toText(value)) setText(toText(value))
    // eslint-disable-next-line react-hooks/exhaustive-deps -- синхронизация только при расхождении
  }, [value])
  return (
    <textarea
      rows={2}
      className={`${input} resize-y font-mono text-[12.5px]`}
      placeholder={placeholder || 'KEY=value'}
      value={text}
      onChange={(e) => { setText(e.target.value); onChange(parseEnv(e.target.value)) }}
    />
  )
}


export function Field({ title, hint, children, className = '' }: { title: string; hint?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <div className={className}>
      <label className={label}>{title}</label>
      {children}
      {hint && <div className="mt-1 text-[11px] leading-snug text-faint">{hint}</div>}
    </div>
  )
}

export function Section({ title, hint, children, right }: { title: string; hint?: string; children: ReactNode; right?: ReactNode }) {
  return (
    <section className="rounded-xl border border-line bg-surface">
      <div className="flex items-start gap-2 border-b border-line/60 px-4 py-2.5">
        <div className="min-w-0 flex-1">
          <div className="text-sm font-medium">{title}</div>
          {hint && <div className="mt-0.5 text-[11px] text-faint">{hint}</div>}
        </div>
        {right}
      </div>
      <div className="space-y-3 p-4">{children}</div>
    </section>
  )
}

