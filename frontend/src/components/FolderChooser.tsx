import { ArrowUp, ChevronRight, Folder, FolderOpen, HardDrive, Loader2, Monitor } from '../lib/icons'
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { api } from '../api'
import { breadcrumbs, samePath, sortEntries, type Listing, type Roots } from '../lib/explorer'

/**
 * Компактный выбор папки: только разрешённые папки, навигация по вложенным папкам
 * и кнопка «Добавить папку». Без файлов, фильтров, сортировок и прочей обвязки проводника.
 */
export function FolderChooser({ initialPath, pickLabel = 'Добавить папку', added = [], onPick, onNaturalHeight }: {
  initialPath?: string
  pickLabel?: string
  /** Уже добавленные папки: повторно выбрать ту же нельзя. */
  added?: string[]
  onPick: (path: string) => void
  /** Высота, нужная, чтобы показать всё содержимое списка без прокрутки (шапка, список, подвал). */
  onNaturalHeight?: (height: number) => void
}) {
  const [roots, setRoots] = useState<Roots | null>(null)
  const [rootsError, setRootsError] = useState('')
  const [rootRevision, setRootRevision] = useState(0)
  const [path, setPath] = useState(initialPath || '')
  const [listing, setListing] = useState<(Listing & { requested: string }) | null>(null)
  const [loading, setLoading] = useState(!!initialPath)
  const [error, setError] = useState('')
  const [revision, setRevision] = useState(0)
  const rootRef = useRef<HTMLElement>(null)
  const listRef = useRef<HTMLDivElement>(null)

  // Высота содержимого не зависит от высоты самого списка: считаем шапку, подвал и детей списка,
  // чтобы окно проекта могло растить выбор папки только до этой высоты.
  useLayoutEffect(() => {
    if (!onNaturalHeight || !rootRef.current || !listRef.current) return
    const root = rootRef.current, list = listRef.current
    const style = getComputedStyle(list)
    let height = parseFloat(style.paddingTop) + parseFloat(style.paddingBottom)
    for (const child of Array.from(root.children)) {
      height += child === list
        ? Array.from(list.children).reduce((sum, item) => sum + item.getBoundingClientRect().height, 0)
        : child.getBoundingClientRect().height
    }
    onNaturalHeight(Math.ceil(height))
  })

  useEffect(() => {
    const controller = new AbortController()
    setRootsError('')
    api<Roots>('/api/fs/roots', { signal: controller.signal }).then(setRoots).catch((e) => {
      if (!controller.signal.aborted) setRootsError(e.message)
    })
    return () => controller.abort()
  }, [rootRevision])

  useEffect(() => {
    if (!path) {
      setListing(null)
      setLoading(false)
      setError('')
      return
    }
    const controller = new AbortController()
    setListing(null)
    setError('')
    setLoading(true)
    api<Listing>(`/api/fs/list?path=${encodeURIComponent(path)}&hidden=false`, { signal: controller.signal })
      .then((result) => {
        if (!controller.signal.aborted) setListing({ ...result, requested: path })
      })
      .catch((e) => {
        if (!controller.signal.aborted) setError(e.message || 'Не удалось открыть папку')
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false)
      })
    return () => controller.abort()
  }, [path, revision])

  const ready = !loading && !error && !!listing && samePath(listing.requested, path)
  // Родитель разрешённых папок показывается только как путь к ним — выбрать его нельзя.
  const selectable = ready && listing.allowed !== false
  const currentPath = listing?.path || path
  const folders = useMemo(() => sortEntries((listing?.entries || []).filter((entry) => entry.dir), 'name', false), [listing])
  const crumbs = useMemo(() => breadcrumbs(currentPath), [currentPath])
  const already = !!currentPath && added.some((folder) => samePath(folder, currentPath))
  const places = roots?.places || []

  const go = (next: string) => {
    setError('')
    if (samePath(next, path)) { setRevision((value) => value + 1); return }
    setPath(next)
  }
  const up = () => {
    if (listing?.parent) go(listing.parent)
    else if (path) go('')
  }

  return (
    <section ref={rootRef} aria-label="Выбор папки" className="explorer flex h-full min-h-0 flex-col bg-bg">
      {path && (places.length > 0 || (roots?.drives.length || 0) > 0) && (
        <div className="flex shrink-0 items-center gap-1 overflow-x-auto border-b border-line/60 bg-surface px-2 py-1.5 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
          {places.map((place) => (
            <button key={place.path} type="button" title={place.path} onClick={() => go(place.path)}
              className={`flex h-7 max-w-[13rem] shrink-0 items-center gap-1.5 rounded-full px-2.5 text-xs ${samePath(path, place.path) ? 'bg-surface2 text-fg' : 'text-muted hover:bg-surface2 hover:text-fg'}`}>
              <Folder size={13} className="shrink-0 text-warn" />
              <span className="truncate">{place.name}</span>
            </button>
          ))}
          {roots?.drives.map((drive) => (
            <button key={drive.path} type="button" title={drive.path} onClick={() => go(drive.path)}
              className={`flex h-7 max-w-[13rem] shrink-0 items-center gap-1.5 rounded-full px-2.5 text-xs ${samePath(path, drive.path) ? 'bg-surface2 text-fg' : 'text-muted hover:bg-surface2 hover:text-fg'}`}>
              <HardDrive size={13} className="shrink-0 text-info" />
              <span className="truncate">{drive.name}</span>
            </button>
          ))}
        </div>
      )}

      {path && (
        <div className="flex shrink-0 items-center gap-1 border-b border-line/60 px-2 py-1.5">
          <button type="button" title="На уровень выше" aria-label="На уровень выше" disabled={loading}
            onClick={up} className="explorer-icon">
            <ArrowUp size={16} />
          </button>
          <div className="flex min-w-0 flex-1 items-center overflow-x-auto whitespace-nowrap text-xs [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
            {crumbs.map((part) => (
              <span key={part.path} className="flex shrink-0 items-center">
                <ChevronRight size={11} className="text-faint" />
                <button type="button" title={part.path} onClick={() => go(part.path)} className="rounded-sm px-1.5 py-1 hover:bg-surface2">
                  {part.name}
                </button>
              </span>
            ))}
          </div>
        </div>
      )}

      <div ref={listRef} className="min-h-0 flex-1 overflow-auto overscroll-contain p-1.5" aria-busy={loading}>
        {!path ? (
          rootsError ? (
            <div className="flex flex-col items-center gap-2 px-3 py-8 text-center text-sm text-bad" role="alert">
              {rootsError}
              <button type="button" className="text-xs text-accent" onClick={() => setRootRevision((value) => value + 1)}>Повторить</button>
            </div>
          ) : !roots ? (
            <div className="flex items-center justify-center gap-2 py-10 text-sm text-faint">
              <Loader2 size={18} className="animate-spin" /> Загрузка…
            </div>
          ) : (
            <>
              {places.length > 0 && (
                <>
                  <div className="px-2 pt-1 pb-1.5 text-[11px] text-faint">Разрешённые папки</div>
                  {places.map((place) => (
                    <button key={place.path} type="button" onClick={() => go(place.path)} title={place.path}
                      className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left hover:bg-surface2">
                      <FolderOpen size={19} className="shrink-0 text-warn" />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-[13px]">{place.name}</span>
                        <span className="meta block truncate">{place.path}</span>
                      </span>
                      <ChevronRight size={14} className="shrink-0 text-faint" />
                    </button>
                  ))}
                </>
              )}
              {(roots.drives.length > 0) && (
                <>
                  <div className="px-2 pt-3 pb-1.5 text-[11px] text-faint">Диски</div>
                  {roots.drives.map((drive) => (
                    <button key={drive.path} type="button" onClick={() => go(drive.path)} title={drive.path}
                      className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left hover:bg-surface2">
                      <HardDrive size={19} className="shrink-0 text-info" />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-[13px]">{drive.name}</span>
                        <span className="meta block truncate">{drive.path}</span>
                      </span>
                      <ChevronRight size={14} className="shrink-0 text-faint" />
                    </button>
                  ))}
                </>
              )}
              {places.length === 0 && roots.drives.length === 0 && (
                <div className="px-3 py-8 text-center text-sm text-faint">Нет доступных папок</div>
              )}
            </>
          )
        ) : loading ? (
          <div className="flex items-center justify-center gap-2 py-10 text-sm text-faint">
            <Loader2 size={18} className="animate-spin" /> Загрузка папки…
          </div>
        ) : error ? (
          <div className="flex flex-col items-center gap-3 px-3 py-8 text-center">
            <FolderOpen size={30} className="text-faint" />
            <p className="text-sm text-bad" role="alert">{error}</p>
            <div className="flex gap-2 text-xs">
              <button type="button" className="rounded-md border border-line px-2.5 py-1.5 text-muted hover:bg-surface2" onClick={() => setRevision((value) => value + 1)}>Повторить</button>
              <button type="button" className="rounded-md border border-line px-2.5 py-1.5 text-muted hover:bg-surface2" onClick={() => go('')}>
                <Monitor size={12} className="mr-1 inline" /> К разрешённым папкам
              </button>
            </div>
          </div>
        ) : folders.length > 0 ? (
          <div aria-label="Вложенные папки">
            {folders.map((entry) => (
              <button key={entry.path} type="button" title={entry.path}
                onClick={() => go(entry.path)}
                className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-[13px] hover:bg-surface2">
                <Folder size={18} className="shrink-0 text-warn" />
                <span className="min-w-0 flex-1 truncate">{entry.name}</span>
                <ChevronRight size={14} className="shrink-0 text-faint" />
              </button>
            ))}
          </div>
        ) : (
          <div className="flex flex-col items-center gap-1 px-3 py-8 text-center text-sm text-faint">
            <FolderOpen size={28} strokeWidth={1.2} />
            <span>Вложенных папок нет</span>
            <span className="text-[11px]">Текущую папку можно добавить кнопкой ниже</span>
          </div>
        )}
      </div>

      <footer className="flex shrink-0 items-center gap-2 border-t border-line/60 bg-surface px-2.5 py-2">
        <div className="min-w-0 flex-1">
          <div className="truncate text-xs text-muted" title={currentPath || ''}>{currentPath || 'Выберите папку'}</div>
          <div className="mt-0.5 truncate text-[10px] text-faint">
            {path ? (ready ? (selectable ? `Вложенных папок: ${folders.length}` : 'Откройте папку из цепочки ниже') : loading ? 'Загрузка…' : '') : 'Начните с разрешённой папки'}
          </div>
        </div>
        <button type="button" className="explorer-primary inline-flex items-center gap-1.5" disabled={!selectable || !currentPath || already}
          title={already ? 'Эта папка уже есть в проекте' : currentPath || undefined}
          onClick={() => onPick(currentPath)}>
          <FolderOpen size={14} /> {already ? 'Уже в проекте' : selectable ? pickLabel : 'Выберите папку из списка'}
        </button>
      </footer>
    </section>
  )
}
