import { ArrowDown, ArrowLeft, ArrowRight, ArrowUp, Check, ChevronRight, Copy, Download, Eye, EyeOff, File, FileCode2, FileImage, FileText, Folder, FolderOpen, FolderPlus, HardDrive, Home, LayoutGrid, List, Loader2, Menu, Monitor, PanelLeft, Pencil, RefreshCw, Search, Star, X } from '../lib/icons'
import { useEffect, useEffectEvent, useMemo, useRef, useState, type CSSProperties, type KeyboardEvent } from 'react'
import { api } from '../api'
import { downloadFile, fileSize, type Uploaded } from '../lib/files'
import { breadcrumbs, entryType, parentPath, pathName, readSaved, samePath, sortEntries, type Entry, type Listing, type Place, type Roots, type SortKey } from '../lib/explorer'
import { newSession, toast, toggleSidebar, useStore } from '../store'
import { FilePreview } from './FilePreview'
import { ResizeHandle } from './ResizeHandle'
import { clampSize } from '../lib/layout'
import { resetPanelSize, setPanelSize, useLayout } from '../lib/layout-store'
import { useElementSize } from '../lib/use-element-size'
import { usePcName } from '../lib/pc'
import { writeSynced } from '../lib/synced'

export type ExplorerMode = 'browse' | 'files' | 'folder' | 'session'
type Props = {
  mode?: ExplorerMode
  title?: string
  initialPath?: string
  /** Подпись кнопки выбора папки (по умолчанию — про сессию). */
  pickLabel?: string
  openRequest?: { path: string } | null
  onClose?: () => void
  onPickFiles?: (files: Uploaded[]) => void
  onPickFolder?: (path: string, files?: Uploaded[]) => void | Promise<void>
}

const image = /\.(png|jpe?g|gif|webp|bmp|svg)$/i
const code = /\.(py|tsx?|jsx?|html?|css|json|ya?ml|toml|sh|ps1|bat|sql|rs|go|java|c|cpp|h|xml)$/i
function EntryIcon({ entry, size = 18 }: { entry: Pick<Entry, 'name' | 'dir'>; size?: number }) {
  const Icon = entry.dir ? Folder : image.test(entry.name) ? FileImage : code.test(entry.name) ? FileCode2 : /\.(txt|md|log|csv)$/i.test(entry.name) ? FileText : File
  return <Icon size={size} strokeWidth={1.6} className={`shrink-0 ${entry.dir ? 'text-warn' : image.test(entry.name) ? 'text-plan' : code.test(entry.name) ? 'text-info' : 'text-muted'}`} />
}
const date = (value: number) => value ? new Date(value * 1000).toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' }) : '—'

export function FileExplorer({ mode = 'browse', title, initialPath, pickLabel, openRequest, onClose, onPickFiles, onPickFolder }: Props) {
  const pc = usePcName()
  const engine = useStore((s) => s.engine)
  const sessions = useStore((s) => s.sessions)
  const drafts = useStore((s) => s.drafts)
  const [roots, setRoots] = useState<Roots | null>(null)
  const [rootsError, setRootsError] = useState('')
  const [rootRevision, setRootRevision] = useState(0)
  const [history, setHistory] = useState(() => ({ paths: [initialPath ?? localStorage.getItem(`fb:${mode}`) ?? ''], index: 0 }))
  const path = history.paths[history.index]
  const [listing, setListing] = useState<(Listing & { requested: string }) | null>(null)
  const [loading, setLoading] = useState(!!path)
  const [error, setError] = useState('')
  const [hidden, setHidden] = useState(() => readSaved('fb:hidden', false))
  const [query, setQuery] = useState('')
  const [sort, setSort] = useState<SortKey>('name')
  const [descending, setDescending] = useState(false)
  const [layout, setLayout] = useState<'list' | 'grid'>(() => localStorage.getItem('fb:layout') === 'grid' ? 'grid' : 'list')
  const [selected, setSelected] = useState<Entry | null>(null)
  const [picked, setPicked] = useState<Map<string, Entry>>(new Map())
  const [revision, setRevision] = useState(0)
  const [editing, setEditing] = useState(false)
  const [address, setAddress] = useState(path)
  const [resolving, setResolving] = useState(false)
  const [locations, setLocations] = useState(false)
  const [favorites, setFavorites] = useState<Place[]>(() => {
    const saved = readSaved<Place[]>('fb:favorites', [])
    return Array.isArray(saved) ? saved.filter((p) => p && typeof p.path === 'string' && typeof p.name === 'string') : []
  })
  const [mkdirOpen, setMkdirOpen] = useState(false)
  const [folderName, setFolderName] = useState('')
  const [mkdirError, setMkdirError] = useState('')
  const [creating, setCreating] = useState(false)
  const [starting, setStarting] = useState(false)
  const content = useRef<HTMLDivElement>(null)
  const shell = useRef<HTMLDivElement>(null)
  const shellSize = useElementSize(shell)
  const savedNavWidth = useLayout((s) => s.sizes.explorerNav)
  const savedPreviewWidth = useLayout((s) => s.sizes.filePreview)
  const addressRef = useRef<HTMLInputElement>(null)
  const crumbsRef = useRef<HTMLDivElement>(null)
  const addressRequest = useRef<AbortController | null>(null)
  const pendingFile = useRef<string | null>(null)
  const currentPath = listing?.path || path
  const ready = !loading && !error && !!listing && samePath(listing.requested, path)
  // Родитель разрешённых папок (цепочка к PROJECT_ROOTS) — смотреть можно, выбирать/создавать в нём нельзя.
  const allowed = ready && listing?.allowed !== false
  const currentSelection = ready ? selected : null
  const selectedFile = currentSelection && !currentSelection.dir ? currentSelection : null
  const targetFolder = currentSelection?.dir ? currentSelection.path : listing?.path
  const navMax = Math.max(140, Math.min(360, shellSize.width - (selectedFile ? 500 : 260)))
  const navWidth = clampSize(savedNavWidth, { min: 140, max: navMax })
  const previewMax = Math.max(260, shellSize.width - navWidth - 240)
  const previewWidth = clampSize(savedPreviewWidth, { min: 260, max: previewMax })

  useEffect(() => {
    const controller = new AbortController()
    setRootsError('')
    api<Roots>('/api/fs/roots', { signal: controller.signal }).then(setRoots).catch((e) => {
      if (!controller.signal.aborted) setRootsError(e.message)
    })
    return () => controller.abort()
  }, [rootRevision])

  useEffect(() => {
    const controller = new AbortController()
    setSelected(null)
    setListing(null)
    setError('')
    setMkdirOpen(false)
    setAddress(path)
    if (!path) { setLoading(false); localStorage.setItem(`fb:${mode}`, ''); return () => controller.abort() }
    setLoading(true)
    api<Listing>(`/api/fs/list?path=${encodeURIComponent(path)}&hidden=${hidden}`, { signal: controller.signal })
      .then((result) => {
        if (controller.signal.aborted) return
        setListing({ ...result, requested: path })
        localStorage.setItem(`fb:${mode}`, result.path)
        if (pendingFile.current) {
          setSelected(result.entries.find((e) => samePath(e.path, pendingFile.current!)) || null)
          pendingFile.current = null
        }
      })
      .catch((e) => { if (!controller.signal.aborted) setError(e.message) })
      .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    content.current?.scrollTo(0, 0)
    return () => controller.abort()
  }, [path, hidden, revision, mode])

  useEffect(() => () => { addressRequest.current?.abort() }, [])
  useEffect(() => { if (editing) addressRef.current?.select() }, [editing])
  useEffect(() => {
    if (editing || !crumbsRef.current) return
    const node = crumbsRef.current
    const observer = new ResizeObserver(() => { node.scrollLeft = node.scrollWidth })
    observer.observe(node)
    node.scrollLeft = node.scrollWidth
    return () => observer.disconnect()
  }, [path, editing])
  // Вид и избранное проводника — общие для всех устройств.
  useEffect(() => { writeSynced('fb:hidden', JSON.stringify(hidden)) }, [hidden])
  useEffect(() => { writeSynced('fb:layout', layout) }, [layout])
  useEffect(() => { writeSynced('fb:favorites', JSON.stringify(favorites)) }, [favorites])

  const recent = useMemo(() => {
    const result: Place[] = []
    for (const cwd of [...Object.values(drafts), ...sessions.map((s) => s.cwd)]) {
      if (cwd && !result.some((p) => samePath(p.path, cwd))) result.push({ name: pathName(cwd), path: cwd })
      if (result.length === 6) break
    }
    return result
  }, [sessions, drafts])
  const shown = useMemo(() => sortEntries((listing?.entries || []).filter((e) =>
    (mode !== 'folder' || e.dir) && e.name.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())), sort, descending), [listing, query, sort, descending, mode])

  const navigate = (next: string, preservePending = false) => {
    addressRequest.current?.abort()
    setResolving(false)
    setEditing(false)
    setLocations(false)
    setSelected(null)
    setQuery('')
    if (!preservePending) pendingFile.current = null
    if (samePath(next, path)) { setRevision((n) => n + 1); return }
    setLoading(!!next)
    setListing(null)
    setHistory((h) => ({ paths: [...h.paths.slice(0, h.index + 1), next], index: h.index + 1 }))
  }
  const go = (delta: number) => {
    addressRequest.current?.abort()
    setResolving(false)
    setEditing(false)
    setSelected(null)
    setQuery('')
    pendingFile.current = null
    setHistory((h) => ({ ...h, index: Math.max(0, Math.min(h.paths.length - 1, h.index + delta)) }))
  }
  const resolveAddress = async (input = address) => {
    const value = input.trim().replace(/^["']|["']$/g, '')
    if (!value) { navigate(''); return }
    addressRequest.current?.abort()
    const controller = new AbortController()
    addressRequest.current = controller
    setResolving(true)
    try {
      const result = await api<{ path: string; dir: boolean; parent: string }>(`/api/fs/resolve?path=${encodeURIComponent(value)}`, { signal: controller.signal })
      if (controller.signal.aborted) return
      pendingFile.current = result.dir ? null : result.path
      if (!result.dir && pathName(result.path).startsWith('.')) setHidden(true)
      navigate(result.dir ? result.path : result.parent, true)
    } catch (e: any) { if (!controller.signal.aborted) toast(e.message) }
    finally { if (!controller.signal.aborted) setResolving(false) }
  }
  const openRequestedPath = useEffectEvent((target: string) => { void resolveAddress(target) })
  useEffect(() => {
    if (openRequest) openRequestedPath(openRequest.path)
  }, [openRequest])
  const toggleFile = (entry: Entry) => {
    setPicked((prev) => {
      const next = new Map(prev)
      if (next.has(entry.path)) next.delete(entry.path)
      else if (next.size < 20) next.set(entry.path, entry)
      else toast('Не больше 20 файлов за раз')
      return next
    })
  }
  const selectEntry = (entry: Entry) => {
    setSelected(entry)
    if (mode === 'files' && !entry.dir) toggleFile(entry)
  }
  const startSession = async () => {
    if (!allowed || !targetFolder || starting) return
    setStarting(true)
    const files = selectedFile ? [{ path: selectedFile.path, name: selectedFile.name, size: selectedFile.size }] : []
    try {
      if (onPickFolder) await onPickFolder(targetFolder, files)
      else {
        await newSession(targetFolder, engine, files)
        if (mode === 'browse') onClose?.()
      }
    } catch (e: any) { toast(e.message) }
    finally { setStarting(false) }
  }
  const createFolder = async () => {
    if (!allowed || creating || !folderName.trim()) return
    setCreating(true)
    setMkdirError('')
    try {
      const result = await api<{ path: string }>('/api/fs/mkdir', { method: 'POST', json: { path: listing!.path, name: folderName.trim() } })
      setFolderName('')
      navigate(result.path)
    } catch (e: any) { setMkdirError(e.message) }
    finally { setCreating(false) }
  }
  const copyPath = async (value: string) => {
    try { await navigator.clipboard.writeText(value); toast('Путь скопирован') } catch { setAddress(value); setEditing(true) }
  }
  const keyboard = (event: KeyboardEvent<HTMLDivElement>) => {
    const input = event.target instanceof HTMLInputElement || event.target instanceof HTMLSelectElement || event.target instanceof HTMLTextAreaElement
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'l') { event.preventDefault(); setAddress(currentPath); setEditing(true) }
    else if (event.key === 'Escape') {
      if (editing) { setEditing(false); shell.current?.focus() }
      else if (mkdirOpen) setMkdirOpen(false)
      else if (locations) setLocations(false)
      else if (selected) setSelected(null)
      else onClose?.()
    } else if (!input && event.altKey && event.key === 'ArrowLeft') { event.preventDefault(); go(-1) }
    else if (!input && event.altKey && event.key === 'ArrowRight') { event.preventDefault(); go(1) }
    else if (!input && event.altKey && event.key === 'ArrowUp') { event.preventDefault(); navigate(listing?.parent || '') }
  }
  const rowKeyboard = (event: KeyboardEvent<HTMLDivElement>, entry: Entry, index: number) => {
    if (event.target !== event.currentTarget || event.altKey || event.ctrlKey || event.metaKey) return
    if (event.key === 'Enter') { event.preventDefault(); if (entry.dir) navigate(entry.path); else setSelected(entry) }
    else if (event.key === ' ') { event.preventDefault(); selectEntry(entry) }
    else if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
      event.preventDefault()
      const next = event.key === 'Home' ? 0 : event.key === 'End' ? shown.length - 1 : Math.max(0, Math.min(shown.length - 1, index + (event.key === 'ArrowDown' ? 1 : -1)))
      setSelected(shown[next])
      content.current?.querySelectorAll<HTMLElement>('[data-entry]')[next]?.focus()
    }
  }
  const sortBy = (key: SortKey) => { if (key === sort) setDescending(!descending); else { setSort(key); setDescending(key === 'mtime') } }
  const favorite = favorites.some((p) => samePath(p.path, currentPath))
  const locationButton = (place: Place, kind: 'drive' | 'favorite' | 'folder' = 'folder') => {
    const Icon = kind === 'drive' ? HardDrive : kind === 'favorite' ? Star : FolderOpen
    return <button key={place.path} title={place.path} onClick={() => navigate(place.path)} className={`explorer-place ${path && samePath(place.path, currentPath) ? 'is-active' : ''}`}><Icon size={15} className={kind === 'favorite' ? 'text-warn' : ''} /><span className="truncate">{place.name}</span></button>
  }

  return <div ref={shell} tabIndex={-1} onKeyDown={keyboard} data-preview-open={!!selectedFile} style={{ '--explorer-nav-width': `${navWidth}px`, '--preview-width': `${previewWidth}px` } as CSSProperties} className="explorer flex h-full min-h-0 w-full flex-col outline-none">
    <header className="flex h-13 shrink-0 items-center gap-2 border-b border-line/60 px-3 pt-safe md:px-4">
      {!onClose && <button title="Открыть меню" className="explorer-icon md:hidden" onClick={() => toggleSidebar(true)}><Menu size={19} /></button>}
      <Monitor size={18} className="text-accent" />
      <h1 className="min-w-0 flex-1 truncate text-sm font-medium">{title || pc}</h1>
      <span className="explorer-wide-label text-xs text-faint">Файлы на рабочем компьютере</span>
      {onClose && <button aria-label="Закрыть проводник" className="explorer-icon" onClick={onClose}><X size={18} /></button>}
    </header>

    <div className="explorer-location-bar shrink-0 flex-wrap items-center gap-1.5 border-b border-line/60 bg-surface px-2 py-2 md:px-3">
      <div className="flex items-center gap-0.5">
        <button title="Назад (Alt+←)" aria-label="Назад" disabled={history.index === 0} className="explorer-icon" onClick={() => go(-1)}><ArrowLeft size={17} /></button>
        <button title="Вперёд (Alt+→)" aria-label="Вперёд" disabled={history.index === history.paths.length - 1} className="explorer-icon" onClick={() => go(1)}><ArrowRight size={17} /></button>
        <button title="На уровень выше (Alt+↑)" aria-label="На уровень выше" disabled={!path || loading} className="explorer-icon" onClick={() => navigate(listing?.parent || '')}><ArrowUp size={17} /></button>
      </div>
      <div className="flex h-9 min-w-0 flex-1 items-center rounded-lg border border-line bg-bg focus-within:border-accent/60">
        <button title={pc} aria-label={pc} className="explorer-icon shrink-0" onClick={() => navigate('')}><Home size={15} /></button>
        {editing ? <form className="flex min-w-0 flex-1" onSubmit={(e) => { e.preventDefault(); resolveAddress() }}>
          <input ref={addressRef} aria-label="Путь к папке или файлу" placeholder="Путь к папке или файлу…" value={address} onChange={(e) => setAddress(e.target.value)} className="min-w-0 flex-1 bg-transparent font-mono text-xs outline-none" />
          <button title="Перейти" aria-label="Перейти по пути" disabled={resolving} className="explorer-icon">{resolving ? <Loader2 size={15} className="animate-spin" /> : <ArrowRight size={15} />}</button>
        </form> : <div ref={crumbsRef} className="flex min-w-0 flex-1 items-center overflow-x-auto whitespace-nowrap text-xs" aria-label="Текущий путь">
          {!path && <span className="text-muted">{pc}</span>}
          {breadcrumbs(currentPath).map((part) => <span key={part.path} className="flex shrink-0 items-center"><ChevronRight size={12} className="text-faint" /><button title={part.path} className="rounded-sm px-1.5 py-1 hover:bg-surface2" onClick={() => navigate(part.path)}>{part.name}</button></span>)}
          <button aria-label="Ввести путь" title="Ввести путь (Ctrl+L)" className="min-w-6 flex-1 self-stretch" onClick={() => { setAddress(currentPath); setEditing(true) }}>&nbsp;</button>
        </div>}
        {!editing && <button aria-label="Изменить путь" title="Ввести путь (Ctrl+L)" className="explorer-icon" onClick={() => { setAddress(currentPath); setEditing(true) }}><Pencil size={13} /></button>}
        {!editing && path && <button title="Скопировать путь" className="explorer-icon explorer-wide-control" onClick={() => copyPath(currentPath)}><Copy size={14} /></button>}
        <button title="Обновить" aria-label="Обновить" className="explorer-icon" disabled={loading} onClick={() => { setRevision((v) => v + 1); setRootRevision((v) => v + 1) }}><RefreshCw size={14} className={loading ? 'animate-spin' : ''} /></button>
      </div>
      <label className="explorer-filter flex h-9 items-center gap-2 rounded-lg border border-line bg-bg px-2.5">
        <Search size={14} className="shrink-0 text-faint" />
        <input aria-label="Фильтр в текущей папке" placeholder="Фильтр в этой папке" disabled={!allowed} value={query} onChange={(e) => setQuery(e.target.value)} className="min-w-0 flex-1 bg-transparent text-xs outline-none placeholder:text-faint disabled:opacity-40" />
        {query && <button title="Очистить фильтр" onClick={() => setQuery('')}><X size={13} /></button>}
      </label>
    </div>

    <div className="explorer-command-bar shrink-0 items-center gap-1 border-b border-line/60 px-2 py-1.5 text-xs md:px-3">
      <button title="Быстрый доступ и диски" aria-label="Быстрый доступ и диски" aria-expanded={locations} className="explorer-icon explorer-location-toggle" onClick={() => setLocations(!locations)}><PanelLeft size={17} /></button>
      <button disabled={!allowed} title="Новая папка" aria-label="Новая папка" className="explorer-tool" onClick={() => { setMkdirOpen(!mkdirOpen); setMkdirError('') }}><FolderPlus size={15} /><span className="explorer-wide-label">Новая папка</span></button>
      <button disabled={!allowed} title={favorite ? 'Убрать из быстрого доступа' : 'Закрепить в быстром доступе'} aria-pressed={favorite} className="explorer-icon" onClick={() => setFavorites((prev) => favorite ? prev.filter((p) => !samePath(p.path, currentPath)) : [...prev, { name: pathName(currentPath), path: currentPath }])}><Star size={15} className={favorite ? 'fill-warn/20 text-warn' : ''} /></button>
      <span className="mx-1 h-4 border-l border-line" />
      <button title="Показывать скрытые файлы" aria-pressed={hidden} className={`explorer-tool ${hidden ? 'text-accent' : ''}`} onClick={() => setHidden(!hidden)}>{hidden ? <Eye size={15} /> : <EyeOff size={15} />}<span className="explorer-wide-label">Скрытые{listing?.hidden_count ? ` (${listing.hidden_count})` : ''}</span></button>
      <div className="ml-auto flex items-center gap-1">
        <select aria-label="Сортировка" value={sort} onChange={(e) => { setSort(e.target.value as SortKey); setDescending(false) }} className="max-w-28 rounded-md bg-transparent py-1 text-xs outline-none">
          <option value="name">По имени</option><option value="mtime">По дате</option><option value="type">По типу</option><option value="size">По размеру</option>
        </select>
        <button title="Изменить порядок сортировки" aria-label="Изменить порядок сортировки" className="explorer-icon" onClick={() => setDescending(!descending)}><ArrowDown size={14} className={descending ? 'rotate-180' : ''} /></button>
        <button title="Список" aria-label="Список" aria-pressed={layout === 'list'} className={`explorer-icon ${layout === 'list' ? 'bg-surface2 text-fg' : ''}`} onClick={() => setLayout('list')}><List size={17} /></button>
        <button title="Значки" aria-label="Значки" aria-pressed={layout === 'grid'} className={`explorer-icon ${layout === 'grid' ? 'bg-surface2 text-fg' : ''}`} onClick={() => setLayout('grid')}><LayoutGrid size={16} /></button>
      </div>
    </div>
    {mkdirOpen && <form className="flex shrink-0 flex-wrap items-center gap-2 border-b border-line bg-surface px-3 py-2" onSubmit={(e) => { e.preventDefault(); createFolder() }}>
      <FolderPlus size={17} className="text-warn" />
      <input autoFocus aria-label="Название новой папки" placeholder="Название новой папки" value={folderName} onChange={(e) => setFolderName(e.target.value)} className="min-w-0 flex-1 rounded-lg border border-line bg-bg px-2 py-1.5 text-sm outline-none focus:border-accent" />
      <button disabled={creating || !folderName.trim()} className="explorer-primary">{creating ? 'Создание…' : 'Создать'}</button>
      <button type="button" title="Отмена" className="explorer-icon" onClick={() => setMkdirOpen(false)}><X size={16} /></button>
      {mkdirError && <p className="w-full text-xs text-bad" role="alert">{mkdirError}</p>}
    </form>}

    <div className="relative flex min-h-0 flex-1">
      {locations && <div className="explorer-locations-backdrop absolute inset-0 z-10 bg-black/30" onClick={() => setLocations(false)} />}
      <div className={`explorer-nav-shell ${locations ? 'is-open' : ''}`}>
      <nav aria-label="Расположение на ПК" className="explorer-nav">
        <button onClick={() => navigate('')} className={`explorer-place ${!path ? 'is-active' : ''}`}><Monitor size={16} /><span className="truncate">{pc}</span></button>
        <div className="explorer-caption">Быстрый доступ</div>
        {roots?.places.map((p) => locationButton(p))}
        {favorites.map((p) => locationButton(p, 'favorite'))}
        <div className="explorer-caption">Диски</div>
        {roots?.drives.map((d) => locationButton(d, 'drive'))}
        {recent.length > 0 && <><div className="explorer-caption">Недавние папки</div>{recent.slice(0, 5).map((p) => locationButton(p))}</>}
        {rootsError && <div className="p-2 text-xs text-bad">{rootsError}<button className="mt-2 block text-accent" onClick={() => setRootRevision((v) => v + 1)}>Повторить</button></div>}
      </nav>
      <ResizeHandle label="Ширина навигации проводника" value={navWidth} min={140} max={navMax} onChange={(width) => setPanelSize('explorerNav', width)} onReset={() => resetPanelSize('explorerNav')} className="explorer-nav-resizer" />
      </div>

      <div ref={content} className="explorer-file-list min-h-0 min-w-0 flex-1 overflow-auto overscroll-contain bg-bg" aria-busy={loading}>
        {!path ? <div className="p-4 md:p-6">
          <div className="mb-1 flex items-center gap-2"><Monitor size={21} className="text-muted" /><h2 className="text-lg font-medium">{pc}</h2></div>
          <p className="mb-6 text-xs leading-relaxed text-faint">Просматривайте файлы и открывайте сессии в нужной папке.</p>
          {!roots && !rootsError && <Loader2 className="animate-spin text-faint" size={22} />}
          {!!roots?.drives.length && <><h3 className="mb-2 text-xs font-medium text-muted">Устройства и диски</h3><div className="explorer-places-grid mb-6 grid gap-2">
            {roots.drives.map((drive) => <button key={drive.path} onClick={() => navigate(drive.path)} className="flex min-w-0 items-center gap-3 rounded-xl border border-line/70 bg-surface p-4 text-left hover:border-faint">
              <HardDrive size={32} strokeWidth={1.3} className="shrink-0 text-info" /><div className="min-w-0 flex-1"><div className="mb-2 text-sm font-medium">Локальный диск ({drive.name})</div>{drive.total > 0 && <><div className="mb-1.5 h-1.5 overflow-hidden rounded-full bg-surface2"><div className="h-full rounded-full bg-info/60" style={{ width: `${Math.max(0, Math.min(100, 100 * (1 - drive.free / drive.total)))}%` }} /></div><div className="text-[11px] text-faint">Свободно {fileSize(drive.free)} из {fileSize(drive.total)}</div></>}</div><ChevronRight size={14} className="text-faint" />
            </button>)}
          </div></>}
          {[{ label: 'Быстрый доступ', items: [...(roots?.places || []), ...favorites] }, { label: 'Недавние папки', items: recent }].map((group) => group.items.length > 0 && <div key={group.label} className="mb-6"><h3 className="mb-2 text-xs font-medium text-muted">{group.label}</h3><div className="explorer-places-grid grid gap-2">{group.items.map((p, i) => <button key={p.path + i} onClick={() => navigate(p.path)} className="flex min-w-0 items-center gap-3 rounded-lg border border-line/50 px-3 py-3 text-left hover:bg-surface"><Folder size={24} strokeWidth={1.4} className="shrink-0 text-warn" /><div className="min-w-0"><div className="truncate text-sm">{p.name}</div><div className="mt-0.5 truncate text-[11px] text-faint">{p.path}</div></div></button>)}</div></div>)}
          {rootsError && <div className="text-sm text-bad" role="alert">{rootsError}<button className="ml-3 text-accent" onClick={() => setRootRevision((v) => v + 1)}>Повторить</button></div>}
        </div> : loading ? <div className="flex items-center justify-center gap-2 py-16 text-sm text-faint"><Loader2 size={18} className="animate-spin" /> Загрузка папки…</div>
        : error ? <div className="flex flex-col items-center gap-3 px-4 py-16 text-center"><FolderOpen size={36} className="text-faint" /><p className="text-sm text-bad" role="alert">{error}</p><div className="flex gap-2"><button className="explorer-tool border border-line" onClick={() => setRevision((v) => v + 1)}>Повторить</button><button className="explorer-tool border border-line" onClick={() => navigate('')}>{pc}</button></div></div>
        : <>
          {layout === 'list' && <div className="explorer-columns sticky top-0 z-1 border-b border-line/70 bg-bg text-[11px] text-faint">
            {(['name', 'mtime', 'type', 'size'] as SortKey[]).map((key) => <button key={key} onClick={() => sortBy(key)} className={`explorer-column-${key} items-center gap-1 py-2 text-left hover:text-fg ${key === 'size' ? 'justify-end' : ''}`}>{({ name: 'Имя', mtime: 'Дата изменения', type: 'Тип', size: 'Размер' })[key]}{sort === key && <ArrowDown size={10} className={descending ? 'rotate-180' : ''} />}</button>)}
          </div>}
          <div role="listbox" aria-label="Содержимое папки" aria-multiselectable={mode === 'files' || undefined} className={layout === 'grid' ? 'explorer-grid p-3' : 'p-1.5'}>
            {shown.map((entry, index) => {
              const active = currentSelection?.path === entry.path
              const checked = picked.has(entry.path)
              return <div key={entry.path} data-entry tabIndex={0} role="option" aria-selected={mode === 'files' && !entry.dir ? checked : active} aria-label={entry.name} title={entry.path} onKeyDown={(e) => rowKeyboard(e, entry, index)}
                onClick={(e) => { if (e.detail > 1) return; if (entry.dir && window.matchMedia('(pointer: coarse)').matches && !e.ctrlKey) navigate(entry.path); else selectEntry(entry) }}
                onDoubleClick={() => { if (entry.dir) navigate(entry.path); else setSelected(entry) }}
                className={`explorer-entry ${layout === 'grid' ? 'is-grid' : 'explorer-columns'} ${active ? 'is-selected' : ''} ${entry.hidden ? 'opacity-55' : ''}`}>
                <div className={`flex min-w-0 items-center gap-2.5 ${layout === 'grid' ? 'w-full flex-col' : ''}`}>
                  {mode === 'files' && !entry.dir && <input type="checkbox" checked={checked} aria-label={`Выбрать ${entry.name}`} className={`h-4 w-4 shrink-0 accent-accent ${layout === 'grid' ? 'absolute top-2 left-2' : ''}`} onClick={(e) => e.stopPropagation()} onChange={() => { setSelected(entry); toggleFile(entry) }} />}
                  <EntryIcon entry={entry} size={layout === 'grid' ? 40 : 19} />
                  <span className={`min-w-0 text-[13px] ${layout === 'grid' ? 'line-clamp-2 w-full text-center break-words' : 'truncate'}`}>{entry.name}</span>
                </div>
                {layout === 'list' && <><span className="explorer-column-mtime truncate text-[11px] text-faint">{date(entry.mtime)}</span><span className="explorer-column-type truncate text-[11px] text-faint">{entryType(entry)}</span><span className="text-right text-[11px] text-faint">{entry.dir ? <button className="ml-auto flex rounded-sm p-1 hover:bg-line" title={`Открыть папку ${entry.name}`} aria-label={`Открыть папку ${entry.name}`} onClick={(e) => { e.stopPropagation(); navigate(entry.path) }}><ChevronRight size={15} /></button> : fileSize(entry.size)}</span></>}
                {layout === 'grid' && <span className="text-[10px] text-faint">{entry.dir ? 'Папка' : fileSize(entry.size)}</span>}
              </div>
            })}
          </div>
          {!shown.length && <div className="flex flex-col items-center gap-2 px-4 py-14 text-center text-sm text-faint"><FolderOpen size={32} strokeWidth={1} /><span>{query ? 'По этому фильтру ничего не найдено' : mode === 'folder' ? 'Вложенных папок нет' : 'Папка пуста'}</span>{query && <button className="text-xs text-accent" onClick={() => setQuery('')}>Сбросить фильтр</button>}</div>}
          {listing?.truncated && <div className="px-4 py-3 text-xs text-warn">Показаны первые 3000 из {listing.total ?? 'более 3000'} элементов. Фильтр применяется только к показанным файлам.</div>}
        </>}
      </div>

      {selectedFile && <aside aria-label="Предпросмотр файла" className="explorer-preview">
        <ResizeHandle label="Ширина предпросмотра" edge="left" value={previewWidth} min={260} max={previewMax} onChange={(width) => setPanelSize('filePreview', width)} onReset={() => resetPanelSize('filePreview')} className="explorer-preview-resizer" />
        <div className="flex shrink-0 items-start gap-2 border-b border-line/60 p-3"><EntryIcon entry={selectedFile} size={23} /><div className="min-w-0 flex-1"><div className="break-words text-sm font-medium">{selectedFile.name}</div><div className="mt-1 text-[11px] text-faint">{entryType(selectedFile)} · {fileSize(selectedFile.size)}</div><div className="mt-1 text-[11px] text-faint">{date(selectedFile.mtime)}</div></div><button aria-label="Закрыть предпросмотр" title="Закрыть предпросмотр" className="explorer-icon -mt-1 -mr-1" onClick={() => setSelected(null)}><X size={16} /></button></div>
        <div className="flex shrink-0 flex-wrap gap-1 border-b border-line/60 p-2"><button className="explorer-tool" onClick={() => downloadFile(selectedFile.path).catch((e) => toast(e.message))}><Download size={14} /> Скачать</button><button className="explorer-tool" onClick={() => copyPath(selectedFile.path)}><Copy size={14} /> Путь</button></div>
        <div className="min-h-0 flex-1 overflow-auto"><FilePreview key={selectedFile.path} path={selectedFile.path} name={selectedFile.name} onOpenPath={(target) => { void resolveAddress(target) }} /></div>
        <div className="shrink-0 border-t border-line/60 p-3"><div className="break-all font-mono text-[10px] text-faint">{selectedFile.path}</div>{mode !== 'files' && <p className="mt-2 text-[11px] leading-relaxed text-muted">Сессия откроется в папке «{pathName(parentPath(selectedFile.path))}». Файл будет прикреплён к сообщению.</p>}{mode === 'files' && <button className="explorer-tool mt-2 w-full justify-center border border-line" onClick={() => toggleFile(selectedFile)}>{picked.has(selectedFile.path) ? <><Check size={14} /> Файл выбран</> : 'Выбрать файл'}</button>}</div>
      </aside>}
    </div>

    {mode === 'files' && picked.size > 0 && <div aria-label="Выбранные файлы" className="flex shrink-0 gap-1.5 overflow-x-auto border-t border-line/60 bg-surface px-3 py-2">{[...picked.values()].map((entry) => <span key={entry.path} title={entry.path} className="flex max-w-48 shrink-0 items-center gap-1.5 rounded-md border border-line px-2 py-1 text-xs"><File size={12} className="shrink-0 text-accent" /><span className="truncate">{entry.name}</span><button aria-label={`Убрать ${entry.name}`} onClick={() => toggleFile(entry)}><X size={12} /></button></span>)}<button className="shrink-0 px-2 text-xs text-faint hover:text-fg" onClick={() => setPicked(new Map())}>Сбросить</button></div>}
    <footer className="flex shrink-0 items-center gap-3 border-t border-line/60 bg-surface px-3 py-2.5 safe-bottom md:px-4">
      <div className="min-w-0 flex-1"><div className="truncate text-xs text-muted">{mode === 'files' ? picked.size ? `Выбрано файлов: ${picked.size} · ${fileSize([...picked.values()].reduce((sum, e) => sum + e.size, 0))}` : 'Выберите файлы для сообщения' : currentSelection ? currentSelection.name : ready ? `Элементов: ${shown.length}${query ? ` из ${listing.entries.length}` : ''}` : 'Рабочий компьютер'}</div><div className="mt-1 truncate text-[10px] text-faint" title={targetFolder || ''}>{mode === 'files' ? 'Папки открываются двойным щелчком; на телефоне — касанием' : ready ? `${engine === 'codex' ? 'Codex' : 'Claude'} · ${targetFolder}` : 'Выберите диск или папку'}</div></div>
      {mode === 'files' ? <button className="explorer-primary" disabled={!picked.size} onClick={() => onPickFiles?.([...picked.values()].map(({ path, name, size }) => ({ path, name, size })))}>Прикрепить{picked.size ? ` (${picked.size})` : ''}</button>
        : <button className="explorer-primary flex items-center gap-2" disabled={!allowed || starting} onClick={startSession}>{starting ? <Loader2 size={15} className="animate-spin" /> : selectedFile ? <FileText size={15} /> : <FolderOpen size={15} />}<span>{starting ? 'Открываю…' : !allowed ? 'Выберите разрешённую папку' : pickLabel ? pickLabel : selectedFile ? 'Сессия с файлом' : currentSelection?.dir ? 'Сессия в папке' : 'Сессия здесь'}</span></button>}
    </footer>
  </div>
}
