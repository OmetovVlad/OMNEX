import { useEffect, useRef, type CSSProperties } from 'react'
import { FileExplorer, type ExplorerMode } from './FileExplorer'
import { useScrollLock } from './Sheet'
import type { Uploaded } from '../lib/files'
import { ResizeCorner, ResizeHandle } from './ResizeHandle'
import { clampSize } from '../lib/layout'
import { resetPanelSize, setPanelSize, useLayout } from '../lib/layout-store'
import { useElementSize } from '../lib/use-element-size'

/** Общий проводник в режиме выбора; раздел «Рабочий ПК» использует тот же FileExplorer. */
export function FileBrowser(props: {
  mode: ExplorerMode
  title: string
  initialPath?: string
  /** Подпись кнопки выбора папки (по умолчанию — про сессию). */
  pickLabel?: string
  onClose: () => void
  onPickFiles?: (files: Uploaded[]) => void
  onPickFolder?: (path: string, files?: Uploaded[]) => void | Promise<void>
}) {
  const dialog = useRef<HTMLDivElement>(null)
  const available = useElementSize(dialog, { parent: true })
  const savedWidth = useLayout((s) => s.sizes.fileDialogWidth)
  const savedHeight = useLayout((s) => s.sizes.fileDialogHeight)
  const maxWidth = Math.max(320, available.width - 40)
  const minWidth = Math.min(620, maxWidth)
  const maxHeight = Math.max(320, available.height - 40)
  const minHeight = Math.min(360, maxHeight)
  const width = clampSize(savedWidth, { min: minWidth, max: maxWidth })
  const height = clampSize(savedHeight, { min: minHeight, max: maxHeight })
  useScrollLock(true)
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null
    dialog.current?.focus()
    return () => { previous?.focus() }
  }, [])
  return <div className="fixed inset-0 z-50 flex items-stretch justify-center bg-black/60 backdrop-blur-sm max-md:safe-x md:items-center md:p-5 md:pl-[max(1.25rem,var(--sal))] md:pr-[max(1.25rem,var(--sar))]" onClick={props.onClose}>
    <div ref={dialog} role="dialog" aria-modal="true" aria-label={props.title} tabIndex={-1}
      style={{ '--file-dialog-width': `${width}px`, '--file-dialog-height': `${height}px` } as CSSProperties}
      onClick={(e) => e.stopPropagation()}
      onKeyDown={(e) => {
        if (e.key === 'Escape' && !e.defaultPrevented && !(e.target as HTMLElement).closest('.explorer')) props.onClose()
        if (e.key !== 'Tab') return
        const nodes = [...(dialog.current?.querySelectorAll<HTMLElement>('button:not(:disabled), input:not(:disabled), select:not(:disabled), [tabindex="0"]') || [])].filter((n) => n.getClientRects().length)
        const first = nodes[0], last = nodes[nodes.length - 1]
        if (e.shiftKey && (document.activeElement === first || document.activeElement === dialog.current)) { e.preventDefault(); last?.focus() }
        else if (!e.shiftKey && (document.activeElement === last || document.activeElement === dialog.current)) { e.preventDefault(); first?.focus() }
      }}
      className="file-browser-dialog relative bg-bg shadow-2xl outline-none md:rounded-2xl md:border md:border-line">
      <div className="h-full overflow-hidden md:rounded-2xl"><FileExplorer {...props} /></div>
      {/* Края и уголки окна: ручек не видно, размер меняется по курсору у границы (см. .modal-resizer). */}
      <ResizeHandle className="modal-resizer" label="Ширина окна проводника" value={width} min={minWidth} max={maxWidth} scale={2} onChange={(value) => setPanelSize('fileDialogWidth', value)} onReset={() => resetPanelSize('fileDialogWidth')} />
      <ResizeHandle className="modal-resizer" label="Ширина окна проводника слева" edge="left" value={width} min={minWidth} max={maxWidth} scale={2} onChange={(value) => setPanelSize('fileDialogWidth', value)} onReset={() => resetPanelSize('fileDialogWidth')} />
      <ResizeHandle className="modal-resizer" label="Высота окна проводника" edge="bottom" value={height} min={minHeight} max={maxHeight} scale={2} onChange={(value) => setPanelSize('fileDialogHeight', value)} onReset={() => resetPanelSize('fileDialogHeight')} />
      {(['left', 'right'] as const).map((side) => (
        <ResizeCorner key={side} side={side} scale={2}
          width={{ value: width, min: minWidth, max: maxWidth }} height={{ value: height, min: minHeight, max: maxHeight }}
          onChange={(w, h) => { setPanelSize('fileDialogWidth', w); setPanelSize('fileDialogHeight', h) }}
          onReset={() => { resetPanelSize('fileDialogWidth'); resetPanelSize('fileDialogHeight') }} />
      ))}
    </div>
  </div>
}
