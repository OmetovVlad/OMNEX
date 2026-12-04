import { X } from '../../lib/icons'
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { api } from '../../api'
import { languageOf } from '../../lib/git-diff'
import { highlight } from './GitDiff'
import { Avatar, formatDate } from './GitGraph'
import { spinner } from './GitUi'

type BlameCommit = { author: string; email: string; time: number; summary: string; uncommitted: boolean }
type Blame = { file: string; rev: string | null; commits: Record<string, BlameCommit>; lines: { hash: string; text: string }[]; truncated: boolean }

const LINE = 20
const query = (params: Record<string, string | number | boolean | null | undefined>) =>
  new URLSearchParams(Object.entries(params).filter(([, v]) => v !== null && v !== undefined && v !== false).map(([k, v]) => [k, String(v)])).toString()

/** Кто последним менял каждую строку: слева коммит (на первой строке блока), цвет полосы — давность. */
export function BlameView({ root, file, rev, onClose, onSelectCommit, compact }: {
  root: string; file: string; rev: string | null; compact: boolean
  onClose: () => void; onSelectCommit: (hash: string) => void
}) {
  const [data, setData] = useState<Blame | null>(null)
  const [error, setError] = useState('')
  const [ignoreWs, setIgnoreWs] = useState(false)
  const [hover, setHover] = useState<string | null>(null)
  const box = useRef<HTMLDivElement>(null)
  const [scroll, setScroll] = useState(0)
  const [height, setHeight] = useState(500)

  useEffect(() => {
    const controller = new AbortController()
    setData(null); setError('')
    api<Blame>(`/api/git/blame?${query({ path: root, file, rev, ignore_ws: ignoreWs })}`, { signal: controller.signal })
      .then(setData).catch((e) => { if (!controller.signal.aborted) setError(e.message) })
    return () => controller.abort()
  }, [root, file, rev, ignoreWs])
  useLayoutEffect(() => {
    const el = box.current
    if (!el) return
    const ro = new ResizeObserver(() => setHeight(el.clientHeight))
    ro.observe(el)
    return () => ro.disconnect()
  }, [data])

  const lang = useMemo(() => languageOf(file), [file])
  // Давность: самые новые коммиты — яркая полоса, старые — бледная (по рангу, а не по датам)
  const age = useMemo(() => {
    if (!data) return new Map<string, number>()
    const sorted = Object.entries(data.commits).filter(([, c]) => !c.uncommitted).sort((a, b) => a[1].time - b[1].time)
    return new Map(sorted.map(([h], i) => [h, sorted.length > 1 ? i / (sorted.length - 1) : 1]))
  }, [data])
  const html = useMemo(() => (data && data.lines.length <= 8000 ? data.lines.map((l) => highlight(l.text, lang)) : null), [data, lang])

  const gutter = compact ? 150 : 300
  const header = <div className="flex h-9 shrink-0 items-center gap-2 border-b border-line px-3 text-xs">
    <span className="font-medium">Blame</span>
    <span className="min-w-0 flex-1 truncate font-mono text-[11.5px] text-muted" title={file}>{file}<span className="text-faint"> · {rev ? rev.slice(0, 8) : 'рабочая копия'}</span></span>
    <button title="Не учитывать изменения пробелов" aria-pressed={ignoreWs} onClick={() => setIgnoreWs(!ignoreWs)} className={`git-tool-text ${ignoreWs ? 'is-on' : ''}`}>±␣</button>
    <button title="Закрыть blame" aria-label="Закрыть blame" onClick={onClose} className="git-tool-icon"><X size={14} /></button>
  </div>

  if (error) return <div className="flex h-full flex-col">{header}<p className="p-4 text-xs whitespace-pre-wrap text-bad">{error}</p></div>
  if (!data) return <div className="flex h-full flex-col">{header}<div className="flex items-center gap-2 p-4 text-xs text-faint">{spinner(13)} Загрузка blame…</div></div>

  const first = Math.max(0, Math.floor(scroll / LINE) - 20)
  const last = Math.min(data.lines.length, Math.ceil((scroll + height) / LINE) + 20)
  return <div className="flex h-full min-h-0 flex-col">
    {header}
    <div ref={box} onScroll={(e) => setScroll(e.currentTarget.scrollTop)} className="git-diff-scroll min-h-0 flex-1 overflow-auto bg-code font-mono text-[12px]" onMouseLeave={() => setHover(null)}>
      <div style={{ height: data.lines.length * LINE, position: 'relative', minWidth: '100%' }} className="w-max">
        {Array.from({ length: last - first }, (_, k) => {
          const i = first + k
          const line = data.lines[i]
          const c = data.commits[line.hash]
          const start = i === 0 || data.lines[i - 1].hash !== line.hash
          const shade = c.uncommitted ? null : age.get(line.hash) ?? 0
          return <div key={i} className={`git-blame-line ${start ? 'is-start' : ''} ${hover === line.hash ? 'is-hover' : ''}`} style={{ top: i * LINE, height: LINE }}>
            <button className="git-blame-gutter" style={{ width: gutter }} onMouseEnter={() => setHover(line.hash)} onClick={() => !c.uncommitted && onSelectCommit(line.hash)}
              title={c.uncommitted ? 'Не закоммичено' : `${line.hash.slice(0, 10)} · ${c.author} · ${formatDate(c.time, true)}\n${c.summary}\n\nЩелчок — показать коммит`}>
              <span className="git-blame-age" style={{ opacity: shade === null ? 1 : 0.15 + shade * 0.85, background: shade === null ? 'var(--color-warn)' : 'var(--color-accent)' }} />
              {start && (c.uncommitted
                ? <span className="truncate pl-2 font-sans text-[11px] text-warn">Не закоммичено</span>
                : <span className="flex min-w-0 flex-1 items-center gap-1.5 pl-2 font-sans text-[11px]">
                  {!compact && <Avatar name={c.author} email={c.email} size={14} />}
                  <span className="shrink-0 font-mono text-info">{line.hash.slice(0, 7)}</span>
                  {!compact && <span className="min-w-0 flex-1 truncate text-muted">{c.summary}</span>}
                  <span className="shrink-0 text-faint">{formatDate(c.time, false, true)}</span>
                </span>)}
            </button>
            <span className="git-num shrink-0 select-none text-faint">{i + 1}</span>
            {html?.[i] != null
              ? <span className="git-code hljs whitespace-pre" dangerouslySetInnerHTML={{ __html: html[i] || ' ' }} />
              : <span className="git-code whitespace-pre">{line.text || ' '}</span>}
          </div>
        })}
      </div>
      {data.truncated && <p className="sticky left-0 px-3 py-2 font-sans text-[11px] text-warn">Файл слишком большой — показано начало.</p>}
    </div>
  </div>
}
