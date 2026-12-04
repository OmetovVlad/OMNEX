import { Columns2, FileText, Minus, Plus, Rows2, Undo2, WrapText } from '../../lib/icons'
import { diffArrays } from 'diff'
import hljs from 'highlight.js/lib/common'
import powershell from 'highlight.js/lib/languages/powershell'
import dockerfile from 'highlight.js/lib/languages/dockerfile'
import dos from 'highlight.js/lib/languages/dos'
import { Fragment, memo, useEffect, useMemo, useState, type ReactNode } from 'react'
import { languageOf, pairLines, partialPatch, splitRows, type DiffFile, type DiffLine } from '../../lib/git-diff'
import { toast } from '../../store'
import { spinner, useStored } from './GitUi'

hljs.registerLanguage('powershell', powershell)
hljs.registerLanguage('dockerfile', dockerfile)
hljs.registerLanguage('dos', dos)

export type DiffKind = 'commit' | 'unstaged' | 'staged' | 'untracked' | 'conflict'
export type DiffOptions = { view: 'unified' | 'split'; ignoreWs: boolean; context: number; wrap: boolean }
export const DEFAULT_DIFF: DiffOptions = { view: 'unified', ignoreWs: false, context: 3, wrap: false }
export const useDiffOptions = () => useStored<DiffOptions>('git-client:diff', DEFAULT_DIFF)

const RENDER_LIMIT = 4000
const HIGHLIGHT_LIMIT = 6000 // в огромных диффах подсветка синтаксиса выключается — важнее скорость

type ApplyRequest = { patch: string; cached: boolean; reverse: boolean; label: string }

/** Подсветка одной строки: многострочные комментарии могут окраситься неточно, зато быстро. */
export function highlight(text: string, lang: string | null): string | null {
  if (!lang || !hljs.getLanguage(lang) || text.length > 2000) return null
  try { return hljs.highlight(text, { language: lang, ignoreIllegals: true }).value } catch { return null }
}

type Segment = { text: string; changed: boolean }
// Слова — любые буквы (в том числе кириллица) и цифры; пробелы и знаки — отдельными токенами.
const tokens = (text: string) => text.match(/\s+|[\p{L}\p{N}_]+|[^\s\p{L}\p{N}_]/gu) || []

function wordSegments(line: DiffLine, other: DiffLine): Segment[] | null {
  if (line.text.length > 1000 || other.text.length > 1000) return null
  const [from, to] = line.type === 'del' ? [line.text, other.text] : [other.text, line.text]
  const segments: Segment[] = []
  let changedChars = 0
  for (const part of diffArrays(tokens(from), tokens(to))) {
    if (line.type === 'del' ? part.added : part.removed) continue
    const changed = line.type === 'del' ? !!part.removed : !!part.added
    const text = part.value.join('')
    if (changed) changedChars += text.length
    const last = segments[segments.length - 1]
    if (last && last.changed === changed) last.text += text
    else segments.push({ text, changed })
  }
  // Строка переписана почти целиком — подсветка слов только мешает
  if (changedChars > line.text.length * 0.7 && line.text.length > 8) return null
  return segments.some((s) => s.changed) ? segments : null
}

const Code = memo(function Code({ line, html, segments, wrap }: { line: DiffLine; html: string | null; segments: Segment[] | null; wrap: boolean }) {
  const cls = `git-code ${wrap ? 'whitespace-pre-wrap break-all' : 'whitespace-pre'}`
  if (segments) return <span className={cls}>{segments.map((s, i) => s.changed ? <span key={i} className={line.type === 'add' ? 'git-word-add' : 'git-word-del'}>{s.text}</span> : <Fragment key={i}>{s.text}</Fragment>)}</span>
  if (html !== null) return <span className={`${cls} hljs`} dangerouslySetInnerHTML={{ __html: html || ' ' }} />
  return <span className={cls}>{line.text || ' '}</span>
})

export function DiffView({ file, loading, error, truncated, kind, busy, options, onOptions, onApply, header, empty }: {
  file: DiffFile | null
  loading: boolean
  error: string
  truncated?: boolean
  kind: DiffKind
  busy: boolean
  options: DiffOptions
  onOptions: (o: DiffOptions) => void
  onApply?: (req: ApplyRequest) => void
  header?: ReactNode
  empty?: ReactNode
}) {
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [anchor, setAnchor] = useState<string | null>(null)
  const [all, setAll] = useState(false)
  useEffect(() => { setSelected(new Set()); setAnchor(null); setAll(false) }, [file])
  const lang = useMemo(() => (file ? languageOf(file.path) : null), [file])
  const lineCount = useMemo(() => file?.hunks.reduce((n, h) => n + h.lines.length, 0) ?? 0, [file])
  // Подсветка и пары слов считаются один раз на файл
  const prepared = useMemo(() => {
    if (!file) return []
    const syntax = lineCount <= HIGHLIGHT_LIMIT
    return file.hunks.map((h) => {
      const pairs = pairLines(h.lines)
      return h.lines.map((l, i) => {
        const pair = pairs.get(i)
        return { html: syntax ? highlight(l.text, lang) : null, segments: pair !== undefined ? wordSegments(l, h.lines[pair]) : null }
      })
    })
  }, [file, lang, lineCount])

  const editable = !!onApply && (kind === 'unstaged' || kind === 'staged') && !options.ignoreWs && !!file && !file.binary
  const key = (h: number, i: number) => `${h}:${i}`
  const flat = useMemo(() => (file ? file.hunks.flatMap((h, hi) => h.lines.map((l, li) => ({ key: key(hi, li), change: l.type !== 'ctx' }))) : []), [file])
  const toggle = (h: number, i: number, shift: boolean) => {
    if (!editable || file!.hunks[h].lines[i].type === 'ctx') return
    const k = key(h, i)
    setSelected((prev) => {
      const next = new Set(prev)
      if (shift && anchor) {
        const a = flat.findIndex((x) => x.key === anchor), b = flat.findIndex((x) => x.key === k)
        const [from, to] = a < b ? [a, b] : [b, a]
        for (let n = from; n <= to; n++) if (flat[n].change) next.add(flat[n].key)
      } else if (next.has(k)) next.delete(k)
      else next.add(k)
      return next
    })
    setAnchor(k)
  }

  const apply = (choose: (h: number, i: number) => boolean, mode: 'stage' | 'unstage' | 'discard', what: string) => {
    if (!file || !onApply) return
    const reverse = mode !== 'stage'
    const patch = partialPatch(file, choose, reverse)
    if (!patch) return
    onApply({ patch, cached: mode !== 'discard', reverse, label: what })
    setSelected(new Set())
  }
  const selectedCount = selected.size
  const isSelected = (h: number, i: number) => selected.has(key(h, i))

  const toolbar = <div className="flex min-h-9 shrink-0 flex-wrap items-center gap-1 border-b border-line px-2 py-1 text-xs">
    <div className="min-w-[45%] flex-1">{header}</div>
    {file && !file.binary && <span className="shrink-0 font-mono text-[11px]"><span className="text-ok">+{file.added}</span> <span className="text-bad">−{file.removed}</span></span>}
    <span className="mx-1 h-4 w-px shrink-0 bg-line" />
    <button title="Подряд (unified)" aria-pressed={options.view === 'unified'} onClick={() => onOptions({ ...options, view: 'unified' })} className={`git-tool-icon ${options.view === 'unified' ? 'is-on' : ''}`}><Rows2 size={14} /></button>
    <button title="В две колонки (split)" aria-pressed={options.view === 'split'} onClick={() => onOptions({ ...options, view: 'split' })} className={`git-tool-icon ${options.view === 'split' ? 'is-on' : ''}`}><Columns2 size={14} /></button>
    <button title="Переносить длинные строки" aria-pressed={options.wrap} onClick={() => onOptions({ ...options, wrap: !options.wrap })} className={`git-tool-icon ${options.wrap ? 'is-on' : ''}`}><WrapText size={14} /></button>
    <button title="Не учитывать пробелы (построчная подготовка при этом недоступна)" aria-pressed={options.ignoreWs} onClick={() => onOptions({ ...options, ignoreWs: !options.ignoreWs })} className={`git-tool-text ${options.ignoreWs ? 'is-on' : ''}`}>±␣</button>
    <select title="Строк контекста вокруг изменений" value={options.context} onChange={(e) => onOptions({ ...options, context: +e.target.value })} className="h-6 shrink-0 rounded-md border border-line bg-bg px-1 text-[11px] text-muted outline-none">
      {[0, 3, 6, 12, 25, 100, 9999].map((n) => <option key={n} value={n}>{n === 9999 ? 'весь файл' : `${n} строк`}</option>)}
    </select>
  </div>

  let body: ReactNode
  if (error) body = <p className="p-4 text-xs whitespace-pre-wrap text-bad">{error}</p>
  else if (loading && !file) body = <div className="flex items-center gap-2 p-4 text-xs text-faint">{spinner(13)} Загрузка изменений…</div>
  else if (!file) body = <div className="flex h-full flex-col items-center justify-center gap-2 p-6 text-center text-xs text-faint">{empty ?? <><FileText size={26} strokeWidth={1.3} />Выберите файл, чтобы увидеть изменения</>}</div>
  else if (file.binary) body = <p className="p-4 text-xs text-faint">Двоичный файл — содержимое не показывается.</p>
  else if (!file.hunks.length) body = <p className="p-4 text-xs text-faint">{file.modeOnly ? 'Поменялись только права файла.' : file.oldPath ? 'Файл только переименован, содержимое не менялось.' : options.ignoreWs ? 'Изменены только пробелы.' : 'Содержимое не изменилось.'}</p>
  else {
    // Огромный дифф показываем частями: блоки до предела строк, остальное — по кнопке
    let shown = file.hunks.length
    if (!all) for (let h = 0, n = 0; h < file.hunks.length; h++) { if (n > RENDER_LIMIT) { shown = h; break } n += file.hunks[h].lines.length }
    body = <div className={`git-diff font-mono text-[12px] leading-[1.6] ${options.wrap ? '' : 'w-max min-w-full'}`}>
      {file.hunks.slice(0, shown).map((hunk, h) => {
        const hasChanges = hunk.lines.some((l) => l.type !== 'ctx')
        return <div key={h} className="git-hunk">
          <div className="git-hunk-header sticky left-0 flex items-center gap-2 px-2 py-0.5 font-sans">
            <span className="min-w-0 flex-1 truncate font-mono text-[11px] text-info">{hunk.header.replace(/^(@@[^@]*@@).*$/, '$1')}<span className="text-faint"> {hunk.section}</span></span>
            {editable && hasChanges && !busy && <span className="flex shrink-0 gap-1">
              {kind === 'unstaged' && <>
                <button onClick={() => apply((hh) => hh === h, 'stage', 'Блок подготовлен')} className="git-hunk-btn"><Plus size={12} /> Подготовить блок</button>
                <button onClick={() => apply((hh) => hh === h, 'discard', 'Блок отменён')} className="git-hunk-btn is-danger"><Undo2 size={12} /> Отменить блок</button>
              </>}
              {kind === 'staged' && <button onClick={() => apply((hh) => hh === h, 'unstage', 'Блок убран из подготовленных')} className="git-hunk-btn"><Minus size={12} /> Убрать блок</button>}
            </span>}
          </div>
          {options.view === 'unified'
            ? hunk.lines.map((l, i) => <div key={i} className={`git-line is-${l.type} ${isSelected(h, i) ? 'is-selected' : ''}`}>
              <span className={`git-gutter ${editable && l.type !== 'ctx' ? 'is-pickable' : ''}`} onMouseDown={(e) => { if (e.shiftKey) e.preventDefault() }} onClick={(e) => toggle(h, i, e.shiftKey)}
                title={editable && l.type !== 'ctx' ? 'Выбрать строку (Shift — диапазон)' : undefined}>
                <span className="git-num">{l.old ?? ''}</span><span className="git-num">{l.new ?? ''}</span>
              </span>
              <span className="git-sign">{l.type === 'add' ? '+' : l.type === 'del' ? '−' : ''}</span>
              <Code line={l} html={prepared[h][i].html} segments={prepared[h][i].segments} wrap={options.wrap} />
              {l.noEol && <span className="git-noeol" title="Нет перевода строки в конце файла">⏎̸</span>}
            </div>)
            : splitRows(hunk.lines).map((row, r) => <div key={r} className="git-split-row">
              {([row.left, row.right] as const).map((side, s) => side
                ? <div key={s} className={`git-line is-${side.line.type} ${isSelected(h, side.index) ? 'is-selected' : ''}`}>
                  <span className={`git-gutter is-single ${editable && side.line.type !== 'ctx' ? 'is-pickable' : ''}`} onMouseDown={(e) => { if (e.shiftKey) e.preventDefault() }} onClick={(e) => toggle(h, side.index, e.shiftKey)}>
                    <span className="git-num">{(s === 0 ? side.line.old : side.line.new) ?? ''}</span>
                  </span>
                  <span className="git-sign">{side.line.type === 'add' ? '+' : side.line.type === 'del' ? '−' : ''}</span>
                  <Code line={side.line} html={prepared[h][side.index].html} segments={prepared[h][side.index].segments} wrap={options.wrap} />
                </div>
                : <div key={s} className="git-line is-empty" />)}
            </div>)}
        </div>
      })}
      {!all && lineCount > RENDER_LIMIT && <button onClick={() => setAll(true)} className="sticky left-0 m-2 rounded-md border border-line px-3 py-1.5 font-sans text-xs text-muted hover:bg-surface2 hover:text-fg">Показать все строки ({lineCount})</button>}
      {truncated && <p className="sticky left-0 px-3 py-2 font-sans text-[11px] text-warn">Изменения слишком большие — показано начало.</p>}
    </div>
  }

  return <div className="flex h-full min-h-0 min-w-0 flex-col">
    {toolbar}
    {editable && selectedCount > 0 && <div className="flex shrink-0 flex-wrap items-center gap-1.5 border-b border-line bg-accent/8 px-2 py-1 text-xs">
      <span className="text-muted">Выбрано строк: {selectedCount}</span>
      <span className="flex-1" />
      {kind === 'unstaged' && <>
        <button disabled={busy} onClick={() => apply(isSelected, 'stage', 'Строки подготовлены')} className="git-hunk-btn"><Plus size={12} /> Подготовить строки</button>
        <button disabled={busy} onClick={() => apply(isSelected, 'discard', 'Строки отменены')} className="git-hunk-btn is-danger"><Undo2 size={12} /> Отменить строки</button>
      </>}
      {kind === 'staged' && <button disabled={busy} onClick={() => apply(isSelected, 'unstage', 'Строки убраны из подготовленных')} className="git-hunk-btn"><Minus size={12} /> Убрать строки</button>}
      <button onClick={() => setSelected(new Set())} className="git-hunk-btn">Снять выбор</button>
    </div>}
    <div className="git-diff-scroll min-h-0 flex-1 overflow-auto overscroll-contain bg-code">{body}</div>
  </div>
}

export function copyText(text: string, done = 'Скопировано') {
  navigator.clipboard.writeText(text).then(() => toast(done), () => toast(text))
}

