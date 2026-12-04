import { ArrowUp, CircleCheck, GitCommitHorizontal, Minus, Plus, TriangleAlert, Undo2 } from '../../lib/icons'
import { useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../../api'
import { parseDiff } from '../../lib/git-diff'
import type { GitFile, GitStatus } from '../../lib/git'
import { DiffView, useDiffOptions, type DiffKind } from './GitDiff'
import { FileName, STATUS_NAME, STATUS_TONE } from './GitCommitView'
import { Splitter, spinner, useContextMenu, useStored, type MenuEntry } from './GitUi'

type Area = 'unstaged' | 'staged'
type Pick = { area: Area; paths: string[]; focus: string } | null

const query = (params: Record<string, string | number | boolean | null | undefined>) =>
  new URLSearchParams(Object.entries(params).filter(([, v]) => v !== null && v !== undefined && v !== false).map(([k, v]) => [k, String(v)])).toString()
export const withOrig = (files: GitFile[]) => files.flatMap((f) => (f.orig ? [f.path, f.orig] : [f.path]))

function code(file: GitFile, area: Area) {
  if (file.conflict) return '!'
  if (file.untracked) return '?'
  return area === 'staged' ? file.x : file.y
}

export function ChangesView({ status, busy, revision, compact, onStage, onApply, onDiscard, onResolve, onCommit, fileMenu }: {
  status: GitStatus
  busy: string | null
  revision: number
  compact: boolean
  onStage: (files: string[], add: boolean) => Promise<void>
  onApply: (patch: string, cached: boolean, reverse: boolean, label: string) => Promise<void>
  onDiscard: (files: GitFile[], staged: boolean) => Promise<void>
  onResolve: (files: string[], side: 'ours' | 'theirs') => Promise<void>
  onCommit: (message: string, opts: { amend: boolean; all: boolean; push: boolean }) => Promise<boolean>
  fileMenu: (files: GitFile[], area: Area) => MenuEntry[]
}) {
  const openMenu = useContextMenu()
  const unstaged = useMemo(() => status.files.filter((f) => f.unstaged || f.conflict), [status.files])
  const staged = useMemo(() => status.files.filter((f) => f.staged && !f.conflict), [status.files])
  const [pick, setPick] = useState<Pick>(null)
  const [left, setLeft] = useStored('git-client:changes-left', 400)
  const [stagedHeight, setStagedHeight] = useStored('git-client:staged-height', 220)
  const [options, setOptions] = useDiffOptions()

  // Выбор переживает обновления статуса, пока файл ещё в своём списке; иначе — первый файл.
  const list = (area: Area) => (area === 'staged' ? staged : unstaged)
  const current = pick ? list(pick.area).find((f) => f.path === pick.focus) ?? null : null
  useEffect(() => {
    if (pick && current) {
      const alive = pick.paths.filter((p) => list(pick.area).some((f) => f.path === p))
      if (alive.length !== pick.paths.length) setPick({ ...pick, paths: alive.length ? alive : [pick.focus] })
      return
    }
    const first = unstaged[0] ? { area: 'unstaged' as Area, file: unstaged[0] } : staged[0] ? { area: 'staged' as Area, file: staged[0] } : null
    setPick(first ? { area: first.area, paths: [first.file.path], focus: first.file.path } : null)
  }, [unstaged, staged]) // eslint-disable-line react-hooks/exhaustive-deps

  const kind: DiffKind = !current ? 'unstaged' : current.conflict ? 'conflict' : current.untracked ? 'untracked' : pick!.area
  const [diff, setDiff] = useState<{ key: string; patch: string; truncated: boolean; directory: boolean } | null>(null)
  const [diffError, setDiffError] = useState('')
  const diffKey = current ? `${kind}|${current.path}|${current.x}${current.y}|${options.context}|${options.ignoreWs}|${revision}` : ''
  useEffect(() => {
    if (!current) { setDiff(null); return }
    const controller = new AbortController()
    setDiffError('')
    const mode = kind === 'staged' ? 'staged' : kind === 'unstaged' ? 'unstaged' : null
    api<{ patch: string; truncated: boolean; directory: boolean }>(`/api/git/diff?${query({
      path: status.root, file: current.path, orig: kind === 'staged' ? current.orig : null, untracked: current.untracked, mode, context: options.context, ignore_ws: options.ignoreWs,
    })}`, { signal: controller.signal })
      .then((d) => setDiff({ key: diffKey, ...d }))
      .catch((e) => { if (!controller.signal.aborted) setDiffError(e.message) })
    return () => controller.abort()
  }, [diffKey]) // eslint-disable-line react-hooks/exhaustive-deps
  const fresh = diff && diff.key === diffKey ? diff : null
  const parsed = useMemo(() => (fresh ? parseDiff(fresh.patch)[0] ?? null : null), [fresh])

  const select = (area: Area, file: GitFile, e?: React.MouseEvent) => {
    const files = list(area)
    if (e && (e.ctrlKey || e.metaKey) && pick?.area === area) {
      const has = pick.paths.includes(file.path)
      const paths = has ? pick.paths.filter((p) => p !== file.path) : [...pick.paths, file.path]
      setPick({ area, paths: paths.length ? paths : [file.path], focus: file.path })
    } else if (e?.shiftKey && pick?.area === area) {
      const a = files.findIndex((f) => f.path === pick.focus), b = files.findIndex((f) => f.path === file.path)
      const [from, to] = a < b ? [a, b] : [b, a]
      setPick({ area, paths: files.slice(from, to + 1).map((f) => f.path), focus: pick.focus })
    } else setPick({ area, paths: [file.path], focus: file.path })
  }
  const picked = (area: Area) => (pick?.area === area ? list(area).filter((f) => pick.paths.includes(f.path)) : [])
  const toggleStage = async (area: Area, files: GitFile[]) => {
    if (!files.length) return
    const all = list(area)
    const index = all.findIndex((f) => f.path === files[0].path)
    await onStage(withOrig(files), area === 'unstaged')
    // Фокус остаётся в том же списке на следующем файле — удобно идти подряд
    const rest = all.filter((f) => !files.includes(f))
    const next = rest[Math.min(index, rest.length - 1)]
    if (next) setPick({ area, paths: [next.path], focus: next.path })
  }
  const onKey = (area: Area) => (e: React.KeyboardEvent) => {
    const files = list(area)
    if (!files.length) return
    const i = Math.max(0, files.findIndex((f) => f.path === pick?.focus))
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault()
      const next = files[Math.max(0, Math.min(files.length - 1, i + (e.key === 'ArrowDown' ? 1 : -1)))]
      if (e.shiftKey && pick?.area === area) setPick({ area, paths: [...new Set([...pick.paths, next.path])], focus: next.path })
      else setPick({ area, paths: [next.path], focus: next.path })
    } else if (e.key === ' ' || e.key === 'Enter') {
      e.preventDefault()
      if (!busy) void toggleStage(area, picked(area).length ? picked(area) : [files[i]])
    } else if (e.key === 'Delete' && area === 'unstaged') {
      e.preventDefault()
      const chosen = picked(area).filter((f) => !f.conflict)
      if (chosen.length && !busy) void onDiscard(chosen, false)
    } else if ((e.key === 'a' || e.key === 'ф') && (e.ctrlKey || e.metaKey)) {
      e.preventDefault()
      setPick({ area, paths: files.map((f) => f.path), focus: files[i].path })
    }
  }

  const section = (area: Area, files: GitFile[]) => {
    const isStaged = area === 'staged'
    const chosen = picked(area)
    return <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex h-8 shrink-0 items-center gap-1 border-b border-line px-2">
        <h3 className="min-w-0 flex-1 truncate text-[11px] font-medium tracking-wide text-faint uppercase">{isStaged ? 'Подготовлено' : 'Не подготовлено'} · {files.length}</h3>
        {chosen.length > 1 && <span className="text-[11px] text-faint">выбрано {chosen.length}</span>}
        {files.length > 0 && <button disabled={!!busy} onClick={() => void onStage(files.length > 400 ? [] : withOrig(files), !isStaged)}
          className="git-small-btn">{isStaged ? <><Minus size={12} /> Убрать всё</> : <><Plus size={12} /> Подготовить всё</>}</button>}
      </div>
      <div role="listbox" aria-multiselectable="true" aria-label={isStaged ? 'Подготовленные файлы' : 'Неподготовленные файлы'} tabIndex={0} onKeyDown={onKey(area)}
        className="min-h-0 flex-1 overflow-y-auto py-0.5 outline-none">
        {files.map((f) => {
          const c = code(f, area)
          const sel = pick?.area === area && pick.paths.includes(f.path)
          return <div key={f.path} role="option" aria-selected={sel} onClick={(e) => select(area, f, e)} onDoubleClick={() => !busy && void toggleStage(area, [f])}
            onContextMenu={(e) => { e.preventDefault(); if (!sel) select(area, f); openMenu(e, fileMenu(sel ? chosen : [f], area)) }}
            className={`git-file-row group flex items-center gap-1.5 px-2 ${sel ? 'is-selected' : ''} ${pick?.focus === f.path && pick.area === area ? 'is-focus' : ''}`}>
            <span title={STATUS_NAME[c] || c} className={`w-3.5 shrink-0 text-center font-mono text-[11px] font-bold ${STATUS_TONE[c] || 'text-muted'}`}>{c}</span>
            <FileName path={f.path} orig={isStaged ? f.orig : null} strike={c === 'D'} />
            <button disabled={!!busy} tabIndex={-1} onClick={(e) => { e.stopPropagation(); void toggleStage(area, sel && chosen.length > 1 ? chosen : [f]) }}
              title={isStaged ? 'Убрать из подготовленных' : f.conflict ? 'Отметить конфликт решённым' : 'Подготовить'} className="git-file-action">
              {isStaged ? <Minus size={13} /> : <Plus size={13} />}
            </button>
          </div>
        })}
        {!files.length && <p className="px-3 py-3 text-[11px] text-faint">{isStaged ? 'Пока пусто. Подготовьте файлы, блоки или строки — они войдут в коммит.' : 'Всё подготовлено.'}</p>}
      </div>
    </div>
  }

  const conflictBar = current?.conflict && <div className="flex shrink-0 flex-wrap items-center gap-1.5 border-b border-line bg-bad/8 px-2 py-1.5 text-xs">
    <TriangleAlert size={13} className="shrink-0 text-bad" />
    <span className="min-w-0 flex-1 text-bad">Конфликт. Исправьте файл или возьмите одну из версий целиком.</span>
    <button disabled={!!busy} onClick={() => void onResolve([current.path], 'ours')} className="git-hunk-btn">Взять нашу</button>
    <button disabled={!!busy} onClick={() => void onResolve([current.path], 'theirs')} className="git-hunk-btn">Взять их</button>
    <button disabled={!!busy} onClick={() => void onStage([current.path], true)} className="git-hunk-btn"><CircleCheck size={12} /> Решено</button>
  </div>

  const diffPane = <div className="flex h-full min-h-0 flex-col">
    {conflictBar}
    <div className="min-h-0 flex-1">
      <DiffView file={parsed} loading={!!current && !fresh} error={diffError} truncated={fresh?.truncated} kind={kind} busy={!!busy}
        options={options} onOptions={setOptions}
        onApply={(r) => void onApply(r.patch, r.cached, r.reverse, r.label)}
        header={current && <span className="flex min-w-0 items-center gap-1.5">
          <span className="truncate font-mono text-[11.5px]" title={current.path}>{current.path}</span>
          <span className="shrink-0 rounded-sm bg-surface2 px-1 text-[10px] text-muted">{kind === 'staged' ? 'подготовлено' : kind === 'untracked' ? 'новый файл' : kind === 'conflict' ? 'конфликт · против HEAD' : 'не подготовлено'}</span>
          {kind === 'unstaged' && !current.untracked && <button disabled={!!busy} onClick={() => void onDiscard([current], false)} title="Отменить все неподготовленные изменения файла" className="git-tool-icon shrink-0"><Undo2 size={13} /></button>}
        </span>}
        empty={fresh?.directory ? 'Новая папка: подготовьте её, чтобы увидеть каждый файл' : status.files.length ? undefined : <><CircleCheck size={28} strokeWidth={1.3} className="text-ok" />Нет незакоммиченных изменений</>} />
    </div>
  </div>

  const lists = <div className="flex min-h-0 flex-1 flex-col">
    {section('unstaged', unstaged)}
    <Splitter vertical invert value={stagedHeight} min={90} max={700} onChange={setStagedHeight} />
    <div className="flex min-h-0 flex-col" style={{ height: stagedHeight }}>{section('staged', staged)}</div>
  </div>

  const commitBox = <CommitForm status={status} staged={staged.length} busy={busy} onCommit={onCommit} />

  if (compact) return <div className="flex h-full min-h-0 flex-col">
    <div className="flex h-[42%] min-h-0 flex-col">{lists}</div>
    <div className="min-h-0 flex-1 border-y border-line">{diffPane}</div>
    {commitBox}
  </div>
  return <div className="flex h-full min-h-0">
    <div className="flex min-h-0 shrink-0 flex-col" style={{ width: left }}>
      {lists}
      {commitBox}
    </div>
    <Splitter value={left} min={260} max={760} onChange={setLeft} />
    <div className="min-w-0 flex-1">{diffPane}</div>
  </div>
}

function CommitForm({ status, staged, busy, onCommit }: {
  status: GitStatus; staged: number; busy: string | null
  onCommit: (message: string, opts: { amend: boolean; all: boolean; push: boolean }) => Promise<boolean>
}) {
  const key = `git-client:message:${status.root}`
  const [subject, setSubject] = useState(() => sessionStorage.getItem(key + ':s') || '')
  const [body, setBody] = useState(() => sessionStorage.getItem(key + ':b') || '')
  const [amend, setAmend] = useState(false)
  const saved = useRef<{ subject: string; body: string } | null>(null)
  useEffect(() => {
    try { sessionStorage.setItem(key + ':s', subject); sessionStorage.setItem(key + ':b', body) } catch { /* необязательно */ }
  }, [key, subject, body])
  const toggleAmend = async (on: boolean) => {
    setAmend(on)
    if (on) {
      saved.current = { subject, body }
      try {
        const { message } = await api<{ message: string }>(`/api/git/head-message?${query({ path: status.root })}`)
        const [s, ...rest] = message.split('\n')
        setSubject(s); setBody(rest.join('\n').trim())
      } catch { /* оставить как есть */ }
    } else if (saved.current) { setSubject(saved.current.subject); setBody(saved.current.body); saved.current = null }
  }
  const conflicts = status.files.some((f) => f.conflict)
  const all = staged === 0 && !amend
  const nothing = all && (!status.files.length || conflicts)
  const message = [subject.trim(), body.trim()].filter(Boolean).join('\n\n')
  const disabled = !!busy || !subject.trim() || nothing
  const submit = async (push: boolean) => {
    if (disabled) return
    if (await onCommit(message, { amend, all, push })) {
      setSubject(''); setBody(''); setAmend(false); saved.current = null
    }
  }
  const long = subject.length > 72
  return <form className="shrink-0 space-y-1.5 border-t border-line bg-surface p-2" onSubmit={(e) => { e.preventDefault(); void submit(false) }}
    onKeyDown={(e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); void submit(e.shiftKey) } }}>
    <div className="relative">
      <input value={subject} onChange={(e) => setSubject(e.target.value)} aria-label="Заголовок коммита" placeholder="Заголовок коммита"
        className={`h-8 w-full rounded-md border bg-bg px-2.5 pr-9 text-[13px] outline-none placeholder:text-faint focus:border-accent/60 ${long ? 'border-warn/60' : 'border-line'}`} />
      <span className={`pointer-events-none absolute top-1/2 right-2 -translate-y-1/2 font-mono text-[10px] ${long ? 'text-warn' : 'text-faint'}`} title="Хороший заголовок — до 72 символов">{subject.length}</span>
    </div>
    <textarea value={body} onChange={(e) => setBody(e.target.value)} rows={3} aria-label="Описание коммита" placeholder="Описание (необязательно)"
      className="block max-h-60 min-h-12 w-full resize-y rounded-md border border-line bg-bg px-2.5 py-1.5 text-[12.5px] outline-none placeholder:text-faint focus:border-accent/60" />
    <div className="flex flex-wrap items-center gap-2">
      <label className="flex cursor-pointer items-center gap-1.5 text-[12px] text-muted" title="Заменить последний коммит: новое сообщение и подготовленные изменения">
        <input type="checkbox" checked={amend} onChange={(e) => void toggleAmend(e.target.checked)} disabled={!status.oid} className="accent-[var(--color-accent)]" /> Исправить последний (amend)
      </label>
      <span className="min-w-0 flex-1 truncate text-right text-[11px] text-faint">
        {conflicts && all ? 'Сначала разрешите конфликты' : amend ? (staged ? `+ подготовлено: ${staged}` : 'только сообщение') : staged ? `Подготовлено: ${staged}` : status.files.length ? `Войдут все изменения: ${status.total}` : ''}
      </span>
    </div>
    <div className="flex gap-1.5">
      <button type="submit" disabled={disabled} title="Ctrl+Enter" className="explorer-primary flex flex-1 items-center justify-center gap-1.5 disabled:opacity-40">
        {busy === 'commit' ? spinner() : <GitCommitHorizontal size={15} />}{amend ? 'Исправить коммит' : all ? 'Закоммитить всё' : 'Закоммитить'}
      </button>
      <button type="button" disabled={disabled || !status.remotes.length} onClick={() => void submit(true)} title="Закоммитить и сразу отправить (Ctrl+Shift+Enter)"
        className="flex shrink-0 items-center gap-1 rounded-lg border border-line px-2.5 text-xs hover:bg-surface2 disabled:opacity-40">
        <ArrowUp size={14} /> и Push
      </button>
    </div>
  </form>
}
