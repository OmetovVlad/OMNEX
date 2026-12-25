import { Check, FolderOpen, Plus, Star, Trash2 } from '../lib/icons'
import { useState } from 'react'
import { foldPath } from '../lib/format'
import { folderLabel, primaryFolder } from '../lib/sessions'
import { addProjectFolder, closeProjectDialog, createProject, deleteProject, newSession, removeProjectFolder, renameProject, setProjectPrimary, setSessionFolder, toast, useStore } from '../store'

import { errorBox, ghost, input, primary } from './Accounts'
import { FolderChooser } from './FolderChooser'
import { Window, WindowBody } from './Window'

/**
 * Окно проекта: название и папки (одна основная). Папка выбирается в компактном списке разрешённых
 * папок (те же PROJECT_ROOTS, что и в панели «Рабочий ПК»). Для нового проекта папки ещё не сохранены —
 * кнопка «Создать проект» записывает проект в data/projects.json. Файлы на диске не удаляются.
 * Если окно открыто для пустого чата (dialog.sessionId), после создания проекта чат сразу
 * привязывается к его основной папке.
 */
export function ProjectDialog() {
  const dialog = useStore((s) => s.projectDialog)
  const projects = useStore((s) => s.projects)
  const project = dialog?.id ? projects.find((item) => item.id === dialog.id) : undefined
  const [name, setName] = useState(project?.name ?? '')
  const [folders, setFolders] = useState<string[]>(() => (project ? project.folders.map((folder) => folder.path) : []))
  const [primaryPath, setPrimaryPath] = useState<string | null>(project ? primaryFolder(project) : null)
  // Выбор папки открывается по кнопке, а не сразу: окно проекта не должно пугать пустым проводником.
  const [browse, setBrowse] = useState(false)
  // Высота выборщика папок растёт вместе с окном, но не больше, чем нужно его содержимому.
  const [chooserMax, setChooserMax] = useState<number | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const close = () => closeProjectDialog()
  const hideBrowse = () => { setBrowse(false); setChooserMax(null) }

  const addFolder = (path: string) => {
    const value = path.trim()
    if (!value) return
    if (folders.some((folder) => foldPath(folder) === foldPath(value))) {
      setError('Папка уже добавлена')
      return
    }
    setError('')
    setFolders((previous) => [...previous, value])
    setPrimaryPath((previous) => previous ?? value)
  }

  const removeFolder = (path: string) => {
    if (folders.length <= 1) {
      setError('В проекте должна быть хотя бы одна папка')
      return
    }
    const rest = folders.filter((folder) => folder !== path)
    setFolders(rest)
    if (primaryPath === path) setPrimaryPath(rest[0])
  }

  const save = async () => {
    setBusy(true)
    setError('')
    try {
      if (!project) {
        if (!folders.length) throw new Error('Добавьте хотя бы одну папку')
        const created = await createProject(name, folders)
        if (dialog?.sessionId) {
          const primary = primaryFolder(created)
          try {
            if (primary) await setSessionFolder(dialog.sessionId, primary, created.id)
          } catch (e: any) {
            toast(e?.message || 'Проект создан, но чат не удалось привязать')
            close()
            return
          }
          close()
          toast(`Проект «${created.name}» создан`)
          return
        }
        // Новый проект из общего списка: сразу открываем новый чат в нём, чтобы можно было писать.
        close()
        toast(`Проект «${created.name}» создан`)
        const primary = primaryFolder(created)
        if (primary) {
          try {
            await newSession(primary, undefined, [], created.id)
          } catch (e: any) {
            toast(e?.message || 'Проект создан, но новый чат не удалось создать')
          }
        }
        return
      }
      let current = project
      if (name.trim() && name.trim() !== project.name) current = await renameProject(project.id, name.trim())
      const currentPaths = new Set(current.folders.map((folder) => foldPath(folder.path)))
      for (const path of folders) {
        if (!currentPaths.has(foldPath(path))) current = await addProjectFolder(current.id, path)
      }
      for (const folder of current.folders) {
        if (!folders.some((path) => foldPath(path) === foldPath(folder.path))) {
          current = await removeProjectFolder(current.id, folder.path)
        }
      }
      const wanted = primaryPath || primaryFolder(current)
      const currentPrimary = primaryFolder(current)
      if (wanted && foldPath(wanted) !== foldPath(currentPrimary || '')) current = await setProjectPrimary(current.id, wanted)
      close()
      toast('Проект сохранён')
    } catch (e: any) {
      setError(e?.message || 'Не удалось сохранить проект')
    } finally {
      setBusy(false)
    }
  }

  const remove = async () => {
    if (!project) return
    if (!confirm(`Удалить проект «${project.name}»? Чаты и папки на диске останутся, чаты станут обычными.`)) return
    setBusy(true)
    setError('')
    try {
      await deleteProject(project.id)
      close()
      toast(`Проект «${project.name}» удалён`)
    } catch (e: any) {
      setError(e?.message || 'Не удалось удалить проект')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Window
      id="project-dialog"
      title={project ? `Проект «${project.name}»` : 'Новый проект'}
      icon={<FolderOpen size={16} />}
      onClose={close}
      mobile="sheet"
      size={{ w: 600, h: 700 }}
      min={{ w: 380, h: 320 }}
    >
      <WindowBody className="flex flex-col gap-4 pt-4">
        {error && <div className={`${errorBox} shrink-0`}>{error}</div>}
        <label className="block shrink-0 text-[13px] text-muted">
          Название
          <input
            className={`${input} mt-1.5`}
            value={name}
            placeholder={folders[0] ? folderLabel(folders[0]) : 'Например, OMNEX'}
            onChange={(e) => setName(e.target.value)}
            disabled={busy}
          />
        </label>
        <div className="shrink-0">
          <div className="mb-1.5 text-[13px] text-muted">Папки проекта</div>
          <div className="space-y-1">
            {folders.map((path) => {
              const isPrimary = foldPath(primaryPath || '') === foldPath(path)
              return (
                <div key={path} className="flex items-center gap-2 rounded-xl border border-line bg-bg/50 px-3 py-2">
                  <FolderOpen size={15} className="shrink-0 text-muted" />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-[13px]">{folderLabel(path)}</span>
                    <span className="meta block truncate" title={path}>{path}</span>
                  </span>
                  {isPrimary
                    ? <span className="shrink-0 rounded-full bg-accent/15 px-2 py-0.5 text-[11px] text-accent" title="Основная папка проекта">основная</span>
                    : <button type="button" disabled={busy} onClick={() => setPrimaryPath(path)} className={ghost} title="Сделать основной">
                        <Star size={14} /> Основная
                      </button>}
                  <button
                    type="button"
                    aria-label={`Убрать папку ${path}`}
                    title="Убрать папку из проекта (файлы останутся на диске)"
                    disabled={busy || folders.length <= 1}
                    onClick={() => removeFolder(path)}
                    className="shrink-0 rounded-full p-1.5 text-muted hover:bg-bad/10 hover:text-bad disabled:opacity-40"
                  >
                    <Trash2 size={14} />
                  </button>
                </div>
              )
            })}
            {folders.length === 0 && <div className="rounded-xl border border-dashed border-line px-3 py-4 text-center text-sm text-faint">Папок пока нет — добавьте первую</div>}
          </div>
          {!browse && (
            <button type="button" disabled={busy} onClick={() => { setChooserMax(null); setBrowse(true) }} title="Выбрать папку из разрешённых"
              className={`${ghost} mt-2`}>
              <Plus size={14} /> Добавить папку…
            </button>
          )}
        </div>
        {browse && (
          <div
            className="flex min-h-[320px] min-w-0 flex-1 flex-col"
            style={chooserMax !== null ? { maxHeight: chooserMax } : undefined}
          >
            <div className="min-h-0 flex-1 overflow-hidden rounded-xl border border-line">
              <FolderChooser
                initialPath={folders[0] || undefined}
                added={folders}
                pickLabel="Добавить папку"
                onNaturalHeight={(height) => setChooserMax(Math.max(320, height))}
                onPick={(path) => { addFolder(path); hideBrowse() }}
              />
            </div>
          </div>
        )}
        {browse && (
          <div className="flex shrink-0 items-center justify-between gap-2">
            <p className="text-[11px] leading-relaxed text-faint">
              Агенты чатов проекта видят все его папки: основная — рабочая, остальные доступны для чтения и правок.
            </p>
            <button type="button" className={ghost} onClick={hideBrowse}>Скрыть выбор</button>
          </div>
        )}
        {!browse && <p className="shrink-0 text-[11px] leading-relaxed text-faint">
          Агенты чатов проекта видят все его папки: основная — рабочая, остальные доступны для чтения и правок.
        </p>}
        <div className={`flex shrink-0 items-center gap-2 border-t border-line pt-3${browse ? '' : ' mt-auto'}`}>
          <button className={primary} disabled={busy || !folders.length} onClick={() => void save()}>
            <Check size={15} /> {project ? 'Сохранить' : 'Создать проект'}
          </button>
          <button className={ghost} disabled={busy} onClick={close}>Отмена</button>
          {project && <button
            className="ml-auto inline-flex h-8 items-center gap-1.5 rounded-full px-2.5 text-[13px] text-bad hover:bg-bad/10 disabled:opacity-50"
            disabled={busy}
            onClick={() => void remove()}
          >
            <Trash2 size={14} /> Удалить проект
          </button>}
        </div>
      </WindowBody>
    </Window>
  )
}
