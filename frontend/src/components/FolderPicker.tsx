import { Check, FolderOpen, MessageSquare, Monitor, Search } from '../lib/icons'
import { useMemo, useState, type RefObject } from 'react'
import { foldPath } from '../lib/format'
import { folderLabel, listedSessions, primaryFolder, sessionFolder, visibleSessions } from '../lib/sessions'
import type { Uploaded } from '../lib/files'
import { toast, useChatSessions, useStore } from '../store'
import { Dropdown } from './Dropdown'
import { FileBrowser } from './FileBrowser'
import { ProjectAvatar } from './ProjectAvatar'

const coarse = typeof window !== 'undefined' && window.matchMedia('(pointer: coarse)').matches

/**
 * Выбор папки или проекта для чата: «Без папки» — простой чат, проект — чат проекта
 * (папка проекта по умолчанию основная), папка — чат с папкой без проекта.
 */
export function FolderPicker({ anchor, selected, selectedProject, onPick, onClose }: {
  anchor: RefObject<HTMLElement | null>
  selected: string | null
  selectedProject?: string | null
  onPick: (folder: string | null, files: Uploaded[], projectId?: string | null) => Promise<void>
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
  const visibleProjects = useMemo(() => projects.filter((project) => !project.hidden), [projects])
  const recent = useMemo(() => {
    const seen: string[] = []
    const projectFolders = new Set(visibleProjects.flatMap((project) => project.folders.map((folder) => foldPath(folder.path))))
    for (const session of visibleSessions(listedSessions(sessions, hiddenProjects), chatFilter, engine, account)) {
      const folder = sessionFolder(session)
      // папки проектов уже показаны в разделе «Проекты» — в «Недавних папках» они значили бы чат без проекта
      if (folder && !projectFolders.has(foldPath(folder)) && !seen.some((path) => foldPath(path) === foldPath(folder))) seen.push(folder)
    }
    return seen.slice(0, 6)
  }, [sessions, hiddenProjects, chatFilter, engine, account, visibleProjects])
  const search = query.trim().toLowerCase()
  const filteredProjects = visibleProjects.filter((project) => !search
    || project.name.toLowerCase().includes(search)
    || project.folders.some((folder) => folder.path.toLowerCase().includes(search)))
  const pick = async (folder: string | null, files: Uploaded[] = [], projectId: string | null = null) => {
    if (busy) return
    setBusy(true)
    try {
      await onPick(folder, files, projectId)
      onClose()
    } catch (error: any) {
      toast(error.message)
    } finally {
      setBusy(false)
    }
  }
  if (browse) return <FileBrowser mode="session" title="Папка или файл для сессии" initialPath={selected || undefined} onClose={() => setBrowse(false)} onPickFolder={(path, files) => pick(path, files ?? [], null)} />

  const row = (folder: string, label = folderLabel(folder)) => (
    <button key={folder} role="menuitemradio" aria-checked={!selectedProject && !!selected && foldPath(selected) === foldPath(folder)} disabled={busy}
      onClick={() => void pick(folder)} title={folder}
      className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left hover:bg-surface2 disabled:opacity-50">
      <FolderOpen size={15} className="shrink-0 text-muted" />
      <span className="min-w-0 flex-1 truncate">{label}</span>
      {!selectedProject && !!selected && foldPath(selected) === foldPath(folder) && <Check size={15} className="shrink-0 text-accent" />}
    </button>
  )
  return <Dropdown anchor={anchor} onClose={onClose} side="top" width={320} title="Папка или проект для сессии">
    <div className="flex items-center gap-2 border-b border-line px-3 py-2">
      <Search size={14} className="shrink-0 text-faint" />
      <input autoFocus={!coarse} aria-label="Поиск папки или проекта" placeholder="Поиск папки или проекта…" value={query} onChange={(e) => setQuery(e.target.value)}
        className="w-full min-w-0 bg-transparent py-1 text-sm outline-none placeholder:text-faint" />
    </div>
    <div className="px-1 py-1">
      <button role="menuitemradio" aria-checked={!selected && !selectedProject} disabled={busy} onClick={() => void pick(null)}
        className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left hover:bg-surface2 disabled:opacity-50">
        <MessageSquare size={15} className="shrink-0 text-muted" />
        <span className="flex-1">Без папки</span>
        {!selected && !selectedProject && <Check size={15} className="text-accent" />}
      </button>
      {filteredProjects.length > 0 && <>
        <div className="px-3 pt-2 pb-1 text-xs text-faint">Проекты</div>
        {filteredProjects.map((project) => {
          const folder = primaryFolder(project)
          const active = selectedProject === project.id
          return (
            <button key={project.id} role="menuitemradio" aria-checked={active} disabled={busy || !folder}
              onClick={() => void pick(folder, [], project.id)} title={project.folders.map((f) => f.path).join('\n')}
              className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left hover:bg-surface2 disabled:opacity-50">
              <ProjectAvatar name={project.name} size={16} />
              <span className="min-w-0 flex-1 truncate">{project.name}</span>
              {project.folders.length > 1 && <span className="meta shrink-0">{project.folders.length} папки</span>}
              {active && <Check size={15} className="shrink-0 text-accent" />}
            </button>
          )
        })}
      </>}
      {!search && recent.length > 0 && <>
        <div className="px-3 pt-2 pb-1 text-xs text-faint">Недавние папки</div>
        {recent.map((folder) => row(folder))}
      </>}
      {search && filteredProjects.length === 0 && <div className="px-3 py-4 text-center text-sm text-faint">Ничего не найдено</div>}
    </div>
    <div className="border-t border-line px-1 pt-1">
      <button disabled={busy} onClick={() => setBrowse(true)} className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left hover:bg-surface2">
        <Monitor size={15} className="text-muted" /> Открыть папку…
      </button>
    </div>
  </Dropdown>
}
