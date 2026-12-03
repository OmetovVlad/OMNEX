import { Check, FolderOpen, MessageSquare, Monitor, Search } from 'lucide-react'
import { useMemo, useState, type RefObject } from 'react'
import { foldPath } from '../lib/format'
import { folderLabel, listedSessions, sessionFolder, visibleSessions } from '../lib/sessions'
import type { Uploaded } from '../lib/files'
import { toast, useChatSessions, useStore } from '../store'
import { Dropdown } from './Dropdown'
import { FileBrowser } from './FileBrowser'

const coarse = typeof window !== 'undefined' && window.matchMedia('(pointer: coarse)').matches

export function FolderPicker({ anchor, selected, onPick, onClose }: {
  anchor: RefObject<HTMLElement | null>
  selected: string | null
  onPick: (folder: string | null, files: Uploaded[]) => Promise<void>
  onClose: () => void
}) {
  const projects = useStore((s) => s.projects)
  const sessions = useChatSessions()
  const hiddenProjects = useStore((s) => s.hiddenProjects)
  const engine = useStore((s) => s.engine)
  const chatFilter = useStore((s) => s.chatFilter)
  const account = useStore((s) => s.defaultAccount[engine])
  const [query, setQuery] = useState('')
  const [browse, setBrowse] = useState(false)
  const [busy, setBusy] = useState(false)
  const recent = useMemo(() => {
    const seen: string[] = []
    for (const session of visibleSessions(listedSessions(sessions, hiddenProjects), chatFilter, engine, account)) {
      const folder = sessionFolder(session)
      if (folder && !seen.some((path) => foldPath(path) === foldPath(folder))) seen.push(folder)
    }
    return seen.slice(0, 6)
  }, [sessions, hiddenProjects, chatFilter, engine, account])
  const search = query.trim().toLowerCase()
  const filtered = projects.filter((p) => p.path.toLowerCase().includes(search) && (search || !recent.some((path) => foldPath(path) === foldPath(p.path))))
  const pick = async (folder: string | null, files: Uploaded[] = []) => {
    if (busy) return
    setBusy(true)
    try {
      await onPick(folder, files)
      onClose()
    } catch (error: any) {
      toast(error.message)
    } finally {
      setBusy(false)
    }
  }
  if (browse) return <FileBrowser mode="session" title="Папка или файл для сессии" initialPath={selected || undefined} onClose={() => setBrowse(false)} onPickFolder={pick} />

  const row = (folder: string, label = folderLabel(folder)) => (
    <button key={folder} role="menuitemradio" aria-checked={!!selected && foldPath(selected) === foldPath(folder)} disabled={busy}
      onClick={() => void pick(folder)} title={folder}
      className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left hover:bg-surface2 disabled:opacity-50">
      <FolderOpen size={15} className="shrink-0 text-muted" />
      <span className="min-w-0 flex-1 truncate">{label}</span>
      {!!selected && foldPath(selected) === foldPath(folder) && <Check size={15} className="shrink-0 text-accent" />}
    </button>
  )
  return <Dropdown anchor={anchor} onClose={onClose} side="top" width={320} title="Папка для сессии">
    <div className="flex items-center gap-2 border-b border-line px-3 py-2">
      <Search size={14} className="shrink-0 text-faint" />
      <input autoFocus={!coarse} aria-label="Поиск папки" placeholder="Поиск папки…" value={query} onChange={(e) => setQuery(e.target.value)}
        className="w-full min-w-0 bg-transparent py-1 text-sm outline-none placeholder:text-faint" />
    </div>
    <div className="px-1 py-1">
      <button role="menuitemradio" aria-checked={!selected} disabled={busy} onClick={() => void pick(null)}
        className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left hover:bg-surface2 disabled:opacity-50">
        <MessageSquare size={15} className="shrink-0 text-muted" />
        <span className="flex-1">Без папки</span>
        {!selected && <Check size={15} className="text-accent" />}
      </button>
      {!search && recent.length > 0 && <>
        <div className="px-3 pt-2 pb-1 text-xs text-faint">Недавние</div>
        {recent.map((folder) => row(folder))}
      </>}
      {filtered.length > 0 && <>
        <div className="px-3 pt-2 pb-1 text-xs text-faint">Папки</div>
        {filtered.map((p) => row(p.path, p.root ? p.path : p.name))}
      </>}
      {search && filtered.length === 0 && <div className="px-3 py-4 text-center text-sm text-faint">Ничего не найдено</div>}
    </div>
    <div className="border-t border-line px-1 pt-1">
      <button disabled={busy} onClick={() => setBrowse(true)} className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left hover:bg-surface2">
        <Monitor size={15} className="text-muted" /> Открыть папку…
      </button>
    </div>
  </Dropdown>
}
