import { diffLines } from 'diff'
import { useMemo, useState } from 'react'

type Line = { type: 'add' | 'del' | 'ctx'; text: string }

const CONTEXT = 3
const COLLAPSED = 24

function buildLines(oldText: string, newText: string): Line[] {
  const out: Line[] = []
  for (const part of diffLines(oldText, newText)) {
    const lines = part.value.replace(/\n$/, '').split('\n')
    const type = part.added ? 'add' : part.removed ? 'del' : 'ctx'
    for (const text of lines) out.push({ type, text })
  }
  // длинный неизменённый контекст сворачиваем, оставляя по 3 строки у правок
  const keep = out.map((l, i) =>
    l.type !== 'ctx' || out.slice(Math.max(0, i - CONTEXT), i + CONTEXT + 1).some((x) => x.type !== 'ctx'),
  )
  const res: Line[] = []
  let skipped = 0
  out.forEach((l, i) => {
    if (keep[i]) {
      if (skipped) res.push({ type: 'ctx', text: `⋯ ${skipped} без изменений` })
      skipped = 0
      res.push(l)
    } else skipped++
  })
  return res
}

export function Diff({ oldText, newText }: { oldText: string; newText: string }) {
  const lines = useMemo(() => buildLines(oldText, newText), [oldText, newText])
  const [open, setOpen] = useState(false)
  const shown = open ? lines : lines.slice(0, COLLAPSED)
  const added = lines.filter((l) => l.type === 'add').length
  const removed = lines.filter((l) => l.type === 'del').length
  return (
    <div className="overflow-hidden rounded-md border border-line/70 bg-code font-mono text-[12.5px] leading-[1.55]">
      <div className="overflow-x-auto">
        {shown.map((l, i) => (
          // flex + w-max: длинная строка прокручивается целиком, а не переносится между знаком и кодом
          <div
            key={i}
            className={`flex w-max min-w-full ${
              l.type === 'add' ? 'bg-add-bg text-add-fg' : l.type === 'del' ? 'bg-del-bg text-del-fg' : 'text-muted'
            }`}
          >
            <span className="w-6 shrink-0 select-none text-center opacity-60">
              {l.type === 'add' ? '+' : l.type === 'del' ? '−' : ''}
            </span>
            <span className="whitespace-pre pr-3">{l.text || ' '}</span>
          </div>
        ))}
      </div>
      <div className="flex items-center gap-3 border-t border-line/60 px-2 py-1 text-[11px] text-faint">
        <span className="text-ok">+{added}</span>
        <span className="text-bad">−{removed}</span>
        {lines.length > COLLAPSED && (
          <button className="ml-auto hover:text-fg" onClick={() => setOpen(!open)}>
            {open ? 'Свернуть' : `Показать всё (${lines.length} строк)`}
          </button>
        )}
      </div>
    </div>
  )
}
