import { FileText, FolderOpen } from 'lucide-react'
import { openFiles } from '../store'

/** Файл на ПК: по нажатию открывается в проводнике с предпросмотром. */
export function FileChip({ path, name, size, compact = false }: { path: string; name?: string; size?: string; compact?: boolean }) {
  const label = name || path.split(/[\\/]/).pop() || path
  return (
    <button
      type="button"
      title={`Открыть в проводнике: ${path}`}
      disabled={!path}
      onClick={() => openFiles(path)}
      className={`inline-flex max-w-full items-center gap-2 rounded-lg border border-line bg-surface text-left align-middle hover:border-faint disabled:opacity-60 ${compact ? 'px-2 py-0.5 text-xs' : 'px-3 py-2 text-sm'}`}
    >
      <FileText size={compact ? 13 : 16} className="shrink-0 text-accent" />
      <span className="min-w-0 truncate">{label}</span>
      {size && <span className="shrink-0 text-xs text-faint">{size}</span>}
      <FolderOpen size={14} className="shrink-0 text-faint" />
    </button>
  )
}
