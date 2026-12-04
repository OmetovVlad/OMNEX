import { Copy, GitBranch, Search, X } from '../../lib/icons'
import { useEffect, useMemo, useState } from 'react'
import { api } from '../../api'
import { parseDiff } from '../../lib/git-diff'
import { parseRefs, type RefBadge } from '../../lib/git-graph'
import { splitPath, type GitCommit, type GitCommitFile, type GitCommitInfo } from '../../lib/git'
import { copyText, DiffView, useDiffOptions } from './GitDiff'
import { Avatar, formatDate, RefPill } from './GitGraph'
import { Splitter, spinner, useContextMenu, useStored, type MenuEntry } from './GitUi'

const query = (params: Record<string, string | number | boolean | null | undefined>) =>
  new URLSearchParams(Object.entries(params).filter(([, v]) => v !== null && v !== undefined && v !== false).map(([k, v]) => [k, String(v)])).toString()

export const STATUS_TONE: Record<string, string> = { A: 'text-ok', D: 'text-bad', R: 'text-info', C: 'text-info', M: 'text-warn', T: 'text-warn', U: 'text-bad', '?': 'text-ok', '!': 'text-bad' }
export const STATUS_NAME: Record<string, string> = { A: 'добавлен', D: 'удалён', R: 'переименован', C: 'скопирован', M: 'изменён', T: 'сменил тип', U: 'конфликт', '?': 'новый, не отслеживается', '!': 'конфликт' }

export function FileName({ path, orig, strike }: { path: string; orig?: string | null; strike?: boolean }) {
  const { name, dir } = splitPath(path)
  return <span className="flex min-w-0 flex-1 items-baseline gap-1.5" title={orig ? `${orig} → ${path}` : path}>
    <span className={`min-w-0 shrink truncate text-[12.5px] ${strike ? 'line-through decoration-faint' : ''}`}>{name}</span>
    {(dir || orig) && <span className="min-w-0 flex-1 truncate text-[11px] text-faint">{orig ? `← ${orig}` : dir}</span>}
  </span>
}

export function CommitView({ root, commit, known, remotes, upstreams, compact, onSelectCommit, onRefMenu, onRefOpen, fileMenu, actions, base, onSwap, onCloseCompare }: {
  root: string
  commit: string // хеш или stash@{N}
  known: Map<string, GitCommit>
  remotes: string[]
  upstreams: Record<string, string | null>
  compact: boolean
  onSelectCommit: (hash: string) => void
  onRefMenu: (e: React.MouseEvent, badge: RefBadge) => void
  onRefOpen: (badge: RefBadge) => void
  fileMenu: (file: GitCommitFile, commit: string) => MenuEntry[]
  actions: React.ReactNode
  base?: string | null // режим сравнения: изменения от base к commit
  onSwap?: () => void
  onCloseCompare?: () => void
}) {
  const [comparison, setComparison] = useState<{ ahead: number; behind: number } | null>(null)
  const [info, setInfo] = useState<GitCommitInfo | null>(null)
  const [error, setError] = useState('')
  const [file, setFile] = useState<GitCommitFile | null>(null)
  const [filter, setFilter] = useState('')
  const [diff, setDiff] = useState<{ key: string; patch: string; truncated: boolean } | null>(null)
  const [diffError, setDiffError] = useState('')
  const [options, setOptions] = useDiffOptions()
  const openMenu = useContextMenu()
  const [left, setLeft] = useStored('git-client:commit-left', 360)
  const [split, setSplit] = useStored('git-client:commit-header', 210)

  useEffect(() => {
    const controller = new AbortController()
    setInfo(null); setError(''); setFile(null); setDiff(null); setFilter('')
    const request = base
      ? api<{ files: GitCommitFile[]; total: number; ahead: number; behind: number; commit: string }>(`/api/git/compare?${query({ path: root, base, commit })}`, { signal: controller.signal })
        .then((d): GitCommitInfo => {
          setComparison({ ahead: d.ahead, behind: d.behind })
          return { hash: d.commit, author: '', email: '', date: 0, committer: '', committer_email: '', cdate: 0, parents: [], refs: [], message: '', files: d.files, total: d.total, branches: [] }
        })
      : api<GitCommitInfo>(`/api/git/commit?${query({ path: root, commit })}`, { signal: controller.signal })
    request.then((d) => { setInfo(d); setFile(d.files[0] ?? null) })
      .catch((e) => { if (!controller.signal.aborted) setError(e.message) })
    return () => controller.abort()
  }, [root, commit, base])

  const diffKey = file ? `${base}|${commit}|${file.path}|${options.context}|${options.ignoreWs}` : ''
  useEffect(() => {
    if (!file) return
    const controller = new AbortController()
    setDiffError('')
    api<{ patch: string; truncated: boolean }>(`/api/git/commit-diff?${query({ path: root, commit, file: file.path, orig: file.orig, untracked: file.untracked, context: options.context, ignore_ws: options.ignoreWs, base })}`, { signal: controller.signal })
      .then((d) => setDiff({ key: diffKey, ...d }))
      .catch((e) => { if (!controller.signal.aborted) setDiffError(e.message) })
    return () => controller.abort()
  }, [root, commit, base, file, options.context, options.ignoreWs, diffKey])
  const parsed = useMemo(() => (diff && diff.key === diffKey ? parseDiff(diff.patch)[0] ?? null : null), [diff, diffKey])

  if (error) return <p className="p-4 text-xs whitespace-pre-wrap text-bad">{error}</p>
  if (!info) return <div className="flex items-center gap-2 p-4 text-xs text-faint">{spinner(13)} Загрузка коммита…</div>
  const [subject, ...rest] = info.message.split('\n')
  const body = rest.join('\n').trim()
  const stash = commit.startsWith('stash@')
  const badges = parseRefs(info.refs, remotes, upstreams)
  const needle = filter.trim().toLowerCase()
  const files = needle ? info.files.filter((f) => f.path.toLowerCase().includes(needle)) : info.files
  const added = info.files.reduce((n, f) => n + f.added, 0), removed = info.files.reduce((n, f) => n + f.removed, 0)

  const side = (hash: string) => <button onClick={() => onSelectCommit(hash)} className="flex min-w-0 items-center gap-1.5 text-left hover:text-fg" title={hash}>
    <span className="shrink-0 font-mono text-[11px] text-info">{hash.slice(0, 8)}</span><span className="truncate">{known.get(hash)?.subject ?? ''}</span>
  </button>
  const headerBlock = base ? <div className="min-h-0 overflow-y-auto px-3 py-2.5" style={compact ? undefined : { height: split }}>
    <h3 className="text-[13.5px] font-semibold">Сравнение коммитов</h3>
    <div className="mt-2 grid grid-cols-[auto_1fr] items-center gap-x-3 gap-y-1 text-[11.5px] text-muted">
      <span className="text-faint">Было</span>{side(base)}
      <span className="text-faint">Стало</span>{side(info.hash)}
    </div>
    {comparison && <p className="mt-2 text-[11.5px] text-faint">Коммитов только в «стало»: {comparison.ahead} · только в «было»: {comparison.behind}</p>}
    <div className="mt-2.5 flex flex-wrap gap-1">
      {onSwap && <button onClick={onSwap} className="git-small-btn">⇄ Поменять местами</button>}
      {onCloseCompare && <button onClick={onCloseCompare} className="git-small-btn">Закрыть сравнение</button>}
    </div>
  </div> : <div className="min-h-0 overflow-y-auto px-3 py-2.5" style={compact ? undefined : { height: split }}>
    <div className="mb-1.5 flex flex-wrap items-center gap-1">{badges.map((b) => <RefPill key={b.kind + b.name} badge={b} onMenu={onRefMenu} onClick={onRefOpen} />)}</div>
    <h3 className="text-[13.5px] leading-snug font-semibold break-words">{subject || '(без сообщения)'}</h3>
    {body && <p className="mt-1.5 text-[12px] leading-relaxed whitespace-pre-wrap break-words text-muted">{body}</p>}
    <div className="mt-2.5 grid grid-cols-[auto_1fr] items-center gap-x-3 gap-y-1 text-[11.5px]">
      <span className="text-faint">Автор</span>
      <span className="flex min-w-0 items-center gap-1.5"><Avatar name={info.author} email={info.email} size={16} /><span className="truncate" title={info.email}>{info.author}</span><span className="shrink-0 text-faint">{formatDate(info.date, true)}</span></span>
      {(info.committer !== info.author || Math.abs(info.cdate - info.date) > 60) && <>
        <span className="text-faint">Коммитер</span>
        <span className="truncate text-muted" title={info.committer_email}>{info.committer} · {formatDate(info.cdate, true)}</span>
      </>}
      <span className="text-faint">SHA</span>
      <button onClick={() => copyText(info.hash, 'Хеш коммита скопирован')} title="Скопировать полный хеш" className="flex min-w-0 items-center gap-1 justify-self-start rounded-sm font-mono text-[11px] text-muted hover:text-fg">
        <span className="truncate">{stash ? `${commit} · ${info.hash.slice(0, 10)}` : info.hash}</span><Copy size={11} className="shrink-0" />
      </button>
      {info.parents.length > 0 && !stash && <>
        <span className="text-faint">{info.parents.length > 1 ? 'Родители' : 'Родитель'}</span>
        <span className="flex min-w-0 flex-wrap gap-x-2">{info.parents.map((p) => <button key={p} onClick={() => onSelectCommit(p)} title={known.get(p)?.subject || p} className="font-mono text-[11px] text-info hover:underline">{p.slice(0, 8)}</button>)}</span>
      </>}
      {info.branches.length > 0 && <>
        <span className="text-faint">В ветках</span>
        <span className="flex min-w-0 flex-wrap gap-1">{info.branches.slice(0, 8).map((b) => <span key={b} className="flex max-w-48 items-center gap-1 rounded-sm bg-surface2 px-1 text-[10.5px] text-muted"><GitBranch size={9} /><span className="truncate">{b}</span></span>)}
          {info.branches.length > 8 && <span className="text-[10.5px] text-faint">ещё {info.branches.length - 8}</span>}</span>
      </>}
    </div>
    {actions && <div className="mt-2.5 flex flex-wrap gap-1">{actions}</div>}
  </div>

  const fileList = <div className="flex min-h-0 flex-1 flex-col">
    <div className="flex h-8 shrink-0 items-center gap-2 border-y border-line px-2 text-[11px] text-faint">
      <span className="shrink-0">Файлы · {info.total}</span>
      <span className="shrink-0 font-mono"><span className="text-ok">+{added}</span> <span className="text-bad">−{removed}</span></span>
      <label className="ml-auto flex h-6 min-w-0 max-w-44 flex-1 items-center gap-1 rounded-md border border-line bg-bg px-1.5">
        <Search size={11} className="shrink-0" />
        <input value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Фильтр" aria-label="Фильтр файлов" className="min-w-0 flex-1 bg-transparent text-[11px] text-fg outline-none" />
        {filter && <button onClick={() => setFilter('')} aria-label="Очистить"><X size={11} /></button>}
      </label>
    </div>
    <div role="listbox" aria-label="Файлы коммита" tabIndex={0} className="min-h-0 flex-1 overflow-y-auto py-0.5 outline-none"
      onKeyDown={(e) => {
        if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return
        e.preventDefault()
        const i = files.findIndex((f) => f === file)
        const next = files[Math.max(0, Math.min(files.length - 1, i + (e.key === 'ArrowDown' ? 1 : -1)))]
        if (next) setFile(next)
      }}>
      {files.map((f) => <div key={(f.untracked ? 'u:' : '') + f.path} role="option" aria-selected={f === file} onClick={() => setFile(f)}
        onContextMenu={(e) => { e.preventDefault(); setFile(f); openMenu(e, fileMenu(f, commit)) }}
        className={`git-file-row flex items-center gap-1.5 px-2 ${f === file ? 'is-selected' : ''}`}>
        <span title={STATUS_NAME[f.status] || f.status} className={`w-3.5 shrink-0 text-center font-mono text-[11px] font-bold ${STATUS_TONE[f.status] || 'text-muted'}`}>{f.untracked ? '?' : f.status}</span>
        <FileName path={f.path} orig={f.orig} strike={f.status === 'D'} />
        {!f.binary && (f.added > 0 || f.removed > 0) && <span className="shrink-0 font-mono text-[10.5px]"><span className="text-ok">+{f.added}</span> <span className="text-bad">−{f.removed}</span></span>}
      </div>)}
      {!files.length && <p className="px-3 py-3 text-xs text-faint">{needle ? 'Нет совпадений' : 'Файлы не менялись'}</p>}
      {info.total > info.files.length && <p className="px-3 py-2 text-[11px] text-warn">Показаны первые {info.files.length} из {info.total} файлов.</p>}
    </div>
  </div>

  const diffView = <DiffView file={parsed} loading={!!file && !parsed} error={diffError} truncated={diff?.truncated} kind="commit" busy={false}
    options={options} onOptions={setOptions}
    header={file && <span className="flex min-w-0 items-center gap-1.5"><span className={`font-mono text-[11px] font-bold ${STATUS_TONE[file.status] || ''}`}>{file.status}</span><span className="truncate font-mono text-[11.5px]" title={file.path}>{file.orig ? `${file.orig} → ${file.path}` : file.path}</span></span>}
    empty={info.files.length ? undefined : 'В этом коммите нет изменений файлов'} />

  if (compact) return <div className="flex h-full min-h-0 flex-col">
    <div className="max-h-[45%] shrink-0 overflow-y-auto">{headerBlock}</div>
    <div className="flex max-h-[30%] min-h-24 flex-col">{fileList}</div>
    <div className="min-h-0 flex-1 border-t border-line">{diffView}</div>
  </div>
  return <div className="flex h-full min-h-0">
    <div className="flex min-h-0 shrink-0 flex-col" style={{ width: left }}>
      {headerBlock}
      <Splitter vertical value={split} min={80} max={600} onChange={setSplit} />
      {fileList}
    </div>
    <Splitter value={left} min={220} max={720} onChange={setLeft} />
    <div className="min-w-0 flex-1">{diffView}</div>
  </div>
}
