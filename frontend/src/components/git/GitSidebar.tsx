import { Archive, Boxes, Check, ChevronRight, Cloud, Folder, FolderOpen, FolderTree, GitBranch, GitCommitHorizontal, Pencil, Plus, RefreshCw, Search, Server, Tag, X } from '../../lib/icons'
import { useState, type ReactNode } from 'react'
import { branchTree, type BranchNode, type GitBranches, type GitStash, type GitStatus, type GitSubmodule, type GitTag, type GitWorktree } from '../../lib/git'
import { useStored } from './GitUi'

type Local = GitBranches['local'][number]
type Remote = GitBranches['remote'][number]

export function GitSidebar({ status, refs, view, selectedRef, onChanges, onCommits, onLocal, onRemote, onTag, onStash, menus, onNewBranch, onAddRemote, onOpenRepo, onAddWorktree, onUpdateSubmodules, busy }: {
  status: GitStatus
  refs: GitBranches | null
  view: 'changes' | 'commits'
  selectedRef: string | null
  onChanges: () => void
  onCommits: () => void
  onLocal: (b: Local, open: boolean) => void
  onRemote: (b: Remote, open: boolean) => void
  onTag: (t: GitTag) => void
  onStash: (s: GitStash) => void
  menus: {
    local: (e: React.MouseEvent, b: Local) => void
    remote: (e: React.MouseEvent, b: Remote) => void
    remoteGroup: (e: React.MouseEvent, name: string, url: string) => void
    tag: (e: React.MouseEvent, t: GitTag) => void
    stash: (e: React.MouseEvent, s: GitStash) => void
    worktree: (e: React.MouseEvent, w: GitWorktree) => void
    submodule: (e: React.MouseEvent, s: GitSubmodule) => void
  }
  onOpenRepo: (path: string) => void
  onAddWorktree: () => void
  onUpdateSubmodules: () => void
  onNewBranch: () => void
  onAddRemote: () => void
  busy: string | null
}) {
  const [filter, setFilter] = useState('')
  const [closed, setClosed] = useStored<Record<string, boolean>>(`git-client:tree:${status.root}`, {})
  const needle = filter.trim().toLowerCase()
  const match = (name: string) => !needle || name.toLowerCase().includes(needle)
  const isOpen = (key: string, fallback = true) => !!needle || (closed[key] === undefined ? fallback : !closed[key])
  const toggle = (key: string, fallback = true) => setClosed((c) => ({ ...c, [key]: isOpen(key, fallback) }))

  const local = (refs?.local || []).filter((b) => match(b.name))
  const remotes = refs?.remotes?.length ? refs.remotes : status.remotes.map((name) => ({ name, url: '' }))
  const tags = (refs?.tags || []).filter((t) => match(t.name))
  const stashes = status.stashes.filter((s) => match(s.subject))

  const sectionHeader = (key: string, title: string, count: number | null, extra?: ReactNode) =>
    <div className="group flex h-7 items-center gap-1 pr-1.5 pl-1">
      <button onClick={() => toggle(key)} aria-expanded={isOpen(key)} className="flex min-w-0 flex-1 items-center gap-1 text-left text-[10.5px] font-semibold tracking-wider text-faint uppercase hover:text-muted">
        <ChevronRight size={12} className={`shrink-0 transition-transform ${isOpen(key) ? 'rotate-90' : ''}`} />
        <span className="truncate">{title}</span>{count !== null && <span className="font-normal">{count}</span>}
      </button>
      {extra}
    </div>

  const tree = <T,>(scope: string, nodes: BranchNode<T>[], depth: number, leaf: (item: T, label: string, depth: number) => ReactNode, currentPath?: string | null): ReactNode[] =>
    nodes.flatMap((node) => {
      if (node.kind === 'leaf') return [leaf(node.item, node.name, depth)]
      const key = `${scope}:${node.path}`
      const holds = !!currentPath?.startsWith(node.path)
      const open = isOpen(key, holds)
      return [
        <button key={key} onClick={() => toggle(key, holds)} aria-expanded={open} className="git-side-row flex w-full items-center gap-1.5 text-left" style={{ paddingLeft: 10 + depth * 14 }}>
          <ChevronRight size={11} className={`shrink-0 text-faint transition-transform ${open ? 'rotate-90' : ''}`} />
          {open ? <FolderOpen size={13} className="shrink-0 text-faint" /> : <Folder size={13} className="shrink-0 text-faint" />}
          <span className={`min-w-0 flex-1 truncate ${holds ? 'font-medium' : ''}`}>{node.name}</span>
          <span className="shrink-0 text-[10px] text-faint">{node.count}</span>
        </button>,
        ...(open ? tree(scope, node.children, depth + 1, leaf, currentPath) : []),
      ]
    })

  const localLeaf = (b: Local, label: string, depth: number) => <button key={b.name} onClick={() => onLocal(b, false)} onDoubleClick={() => !busy && onLocal(b, true)}
    onContextMenu={(e) => { e.preventDefault(); menus.local(e, b) }} aria-current={b.current || undefined}
    title={`${b.name}${b.upstream ? ` → ${b.upstream}${b.gone ? ' (удалена на сервере)' : ''}` : ''}\nДвойной щелчок — переключиться`}
    className={`git-side-row flex w-full items-center gap-1.5 text-left ${selectedRef === `L:${b.name}` ? 'is-selected' : ''}`} style={{ paddingLeft: 22 + depth * 14 }}>
    {b.current ? <Check size={13} className="shrink-0 text-accent" /> : <GitBranch size={13} className="shrink-0 text-faint" />}
    <span className={`min-w-0 flex-1 truncate ${b.current ? 'font-semibold text-fg' : ''} ${b.gone ? 'text-faint line-through' : ''}`}>{label}</span>
    {b.behind > 0 && <span className="shrink-0 font-mono text-[10.5px] text-info" title={`На сервере новых: ${b.behind}`}>↓{b.behind}</span>}
    {b.ahead > 0 && <span className="shrink-0 font-mono text-[10.5px] text-accent" title={`Не отправлено: ${b.ahead}`}>↑{b.ahead}</span>}
  </button>

  const remoteLeaf = (b: Remote, label: string, depth: number) => <button key={b.name} onClick={() => onRemote(b, false)} onDoubleClick={() => !busy && onRemote(b, true)}
    onContextMenu={(e) => { e.preventDefault(); menus.remote(e, b) }} title={`${b.name}\nДвойной щелчок — создать локальную ветку и переключиться`}
    className={`git-side-row flex w-full items-center gap-1.5 text-left ${selectedRef === `R:${b.name}` ? 'is-selected' : ''}`} style={{ paddingLeft: 22 + depth * 14 }}>
    <GitBranch size={13} className={`shrink-0 ${b.local ? 'text-muted' : 'text-faint'}`} />
    <span className={`min-w-0 flex-1 truncate ${b.local ? '' : 'text-muted'}`}>{label}</span>
  </button>

  const localTree = branchTree(local, (b) => b.name)
  return <nav aria-label="Репозиторий" className="flex h-full min-h-0 flex-col">
    <div className="shrink-0 p-1.5">
      <label className="flex h-7 items-center gap-1.5 rounded-md border border-line bg-bg px-2 focus-within:border-accent/60">
        <Search size={12} className="shrink-0 text-faint" />
        <input value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Фильтр веток, тегов…" aria-label="Фильтр" className="min-w-0 flex-1 bg-transparent text-[12px] outline-none placeholder:text-faint" />
        {filter && <button onClick={() => setFilter('')} aria-label="Очистить"><X size={12} className="text-faint" /></button>}
      </label>
    </div>
    <div className="min-h-0 flex-1 overflow-y-auto pb-3 text-[12.5px]">
      <button onClick={onChanges} className={`git-side-row flex w-full items-center gap-2 pl-2.5 text-left ${view === 'changes' ? 'is-selected' : ''}`}>
        <Pencil size={14} className={status.total ? 'text-warn' : 'text-faint'} />
        <span className="min-w-0 flex-1 truncate">Локальные изменения</span>
        {status.total > 0 && <span className="shrink-0 rounded-full bg-warn/15 px-1.5 text-[10.5px] font-medium text-warn">{status.total}</span>}
      </button>
      <button onClick={onCommits} className={`git-side-row flex w-full items-center gap-2 pl-2.5 text-left ${view === 'commits' && !selectedRef ? 'is-selected' : ''}`}>
        <GitCommitHorizontal size={14} className="text-faint" />
        <span className="min-w-0 flex-1 truncate">Все коммиты</span>
      </button>

      <div className="mt-2">
        {sectionHeader('branches', 'Ветки', refs ? local.length : null,
          <button onClick={onNewBranch} disabled={!!busy} title="Новая ветка" aria-label="Новая ветка" className="git-side-add"><Plus size={13} /></button>)}
        {isOpen('branches') && <>
          {tree('L', localTree, 0, localLeaf, status.branch)}
          {refs && !local.length && <p className="px-6 py-1 text-[11px] text-faint">{needle ? 'Нет совпадений' : 'Веток нет'}</p>}
        </>}
      </div>

      <div className="mt-1">
        {sectionHeader('remotes', 'Remotes', remotes.length,
          <button onClick={onAddRemote} disabled={!!busy} title="Добавить remote" aria-label="Добавить remote" className="git-side-add"><Plus size={13} /></button>)}
        {isOpen('remotes') && remotes.map((r) => {
          const branches = (refs?.remote || []).filter((b) => b.remote === r.name && match(b.name))
          const key = `remote:${r.name}`
          const open = isOpen(key)
          return <div key={r.name}>
            <button onClick={() => toggle(key)} onContextMenu={(e) => { e.preventDefault(); menus.remoteGroup(e, r.name, r.url) }} aria-expanded={open} title={r.url}
              className="git-side-row flex w-full items-center gap-1.5 pl-2.5 text-left">
              <ChevronRight size={11} className={`shrink-0 text-faint transition-transform ${open ? 'rotate-90' : ''}`} />
              <Server size={13} className="shrink-0 text-faint" />
              <span className="min-w-0 flex-1 truncate">{r.name}</span>
              <span className="shrink-0 text-[10px] text-faint">{branches.length}</span>
            </button>
            {open && tree(`R:${r.name}`, branchTree(branches, (b) => b.short), 1, remoteLeaf)}
          </div>
        })}
        {isOpen('remotes') && !remotes.length && <p className="flex items-center gap-1.5 px-6 py-1 text-[11px] text-faint"><Cloud size={12} /> Нет удалённых репозиториев</p>}
      </div>

      <div className="mt-1">
        {sectionHeader('tags', 'Теги', refs ? tags.length : null)}
        {isOpen('tags') && tags.slice(0, needle ? 500 : 200).map((t) => <button key={t.name} onClick={() => onTag(t)} onContextMenu={(e) => { e.preventDefault(); menus.tag(e, t) }}
          title={t.subject ? `${t.name}: ${t.subject}` : t.name}
          className={`git-side-row flex w-full items-center gap-1.5 pl-6 text-left ${selectedRef === `T:${t.name}` ? 'is-selected' : ''}`}>
          <Tag size={12} className="shrink-0 text-faint" /><span className="min-w-0 flex-1 truncate">{t.name}</span>
        </button>)}
        {isOpen('tags') && refs && !tags.length && <p className="px-6 py-1 text-[11px] text-faint">{needle ? 'Нет совпадений' : 'Тегов нет'}</p>}
      </div>

      {refs?.worktrees ? <div className="mt-1">
        {sectionHeader('worktrees', 'Worktrees', refs?.worktrees?.length ?? 0,
          <button onClick={onAddWorktree} disabled={!!busy} title="Новая рабочая копия (worktree)" aria-label="Новая рабочая копия" className="git-side-add"><Plus size={13} /></button>)}
        {isOpen('worktrees') && (refs?.worktrees || []).filter((w) => !w.bare).map((w) => <button key={w.path} title={`${w.path}\n${w.current ? 'Открыта сейчас' : w.allowed ? 'Двойной щелчок — открыть' : 'Вне разрешённых папок'}`}
          onDoubleClick={() => !w.current && w.allowed && onOpenRepo(w.path)} onContextMenu={(e) => { e.preventDefault(); menus.worktree(e, w) }}
          className="git-side-row flex w-full items-center gap-1.5 pl-6 text-left">
          {w.current ? <Check size={12} className="shrink-0 text-accent" /> : <FolderTree size={12} className="shrink-0 text-faint" />}
          <span className={`min-w-0 flex-1 truncate ${w.current ? 'font-medium text-fg' : ''}`}>{w.path.split(/[\\/]/).pop()}</span>
          <span className="max-w-24 shrink-0 truncate text-[10.5px] text-faint">{w.branch ?? (w.head ? w.head.slice(0, 7) : '')}</span>
        </button>)}
      </div> : null}

      {(refs?.submodules?.length ?? 0) > 0 && <div className="mt-1">
        {sectionHeader('submodules', 'Submodules', refs!.submodules!.length,
          <button onClick={onUpdateSubmodules} disabled={!!busy} title="Обновить все (submodule update --init --recursive)" aria-label="Обновить подмодули" className="git-side-add"><RefreshCw size={12} /></button>)}
        {isOpen('submodules') && refs!.submodules!.map((s) => <button key={s.path} title={`${s.path} @ ${s.head.slice(0, 10)}
${{ ok: 'Актуален', missing: 'Не загружен — обновите', changed: 'Коммит отличается от записанного', conflict: 'Конфликт' }[s.state]}
Двойной щелчок — открыть`}
          onDoubleClick={() => s.allowed && s.state !== 'missing' && onOpenRepo(s.abs)} onContextMenu={(e) => { e.preventDefault(); menus.submodule(e, s) }}
          className="git-side-row flex w-full items-center gap-1.5 pl-6 text-left">
          <Boxes size={12} className={`shrink-0 ${s.state === 'ok' ? 'text-faint' : s.state === 'missing' ? 'text-faint opacity-50' : 'text-warn'}`} />
          <span className={`min-w-0 flex-1 truncate ${s.state === 'missing' ? 'text-faint' : ''}`}>{s.path}</span>
          {s.state !== 'ok' && <span className={`shrink-0 text-[10px] ${s.state === 'missing' ? 'text-faint' : 'text-warn'}`}>{s.state === 'missing' ? 'не загружен' : s.state === 'changed' ? 'сдвинут' : 'конфликт'}</span>}
        </button>)}
      </div>}

      <div className="mt-1">
        {sectionHeader('stashes', 'Stash', stashes.length)}
        {isOpen('stashes') && stashes.map((s) => <button key={s.index} onClick={() => onStash(s)} onContextMenu={(e) => { e.preventDefault(); menus.stash(e, s) }}
          title={`stash@{${s.index}} · ${s.subject}`}
          className={`git-side-row flex w-full items-center gap-1.5 pl-6 text-left ${selectedRef === `S:${s.index}` ? 'is-selected' : ''}`}>
          <Archive size={12} className="shrink-0 text-faint" /><span className="min-w-0 flex-1 truncate">{s.subject.replace(/^(On|WIP on) [^:]+: /, '')}</span>
        </button>)}
        {isOpen('stashes') && !stashes.length && <p className="px-6 py-1 text-[11px] text-faint">Пусто</p>}
      </div>
    </div>
  </nav>
}
