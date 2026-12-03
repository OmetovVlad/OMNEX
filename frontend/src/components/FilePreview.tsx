import { BookOpen, Code2, FileQuestion, Loader2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { api } from '../api'
import { LocalImage } from './LocalImage'
import { Markdown } from './Markdown'

type Preview = { kind: 'text' | 'image' | 'unsupported'; content?: string; encoding?: string; truncated?: boolean; reason?: string }

export function FilePreview({ path, name, onOpenPath }: { path: string; name: string; onOpenPath?: (path: string) => void }) {
  const [preview, setPreview] = useState<Preview | null>(null)
  const [error, setError] = useState('')
  const [source, setSource] = useState(false)
  const markdown = /\.(md|markdown|mdown)$/i.test(name)
  useEffect(() => {
    const controller = new AbortController()
    setPreview(null)
    setError('')
    api<Preview>(`/api/fs/preview?path=${encodeURIComponent(path)}`, { signal: controller.signal })
      .then(setPreview).catch((e) => { if (!controller.signal.aborted) setError(e.message) })
    return () => controller.abort()
  }, [path])

  if (error) return <div className="p-4 text-sm text-bad" role="alert">{error}</div>
  if (!preview) return <div className="flex justify-center p-8 text-faint"><Loader2 size={20} className="animate-spin" /></div>
  if (preview.kind === 'image') return <div className="p-3"><LocalImage key={path} src={path} alt={name} /></div>
  if (preview.kind === 'text') return <>
    {markdown && <div role="tablist" aria-label="Отображение Markdown" className="flex gap-1 border-b border-line/60 px-3 py-2">
      <button role="tab" aria-selected={!source} onClick={() => setSource(false)} className={`explorer-tool ${!source ? 'bg-surface2 text-fg' : ''}`}><BookOpen size={14} /> Просмотр</button>
      <button role="tab" aria-selected={source} onClick={() => setSource(true)} className={`explorer-tool ${source ? 'bg-surface2 text-fg' : ''}`}><Code2 size={14} /> Исходник</button>
    </div>}
    <div className="border-b border-line/60 px-3 py-2 text-[11px] text-faint">Только просмотр · {preview.encoding}{preview.truncated && ' · первые 256 КБ'}</div>
    {markdown && !source ? <article aria-label="Документ Markdown" className="p-4 text-sm leading-relaxed md:p-5"><Markdown text={preview.content || 'Пустой файл'} documentPath={path} onOpenPath={onOpenPath} /></article>
      : <pre aria-label="Исходный текст файла" className="m-0 overflow-auto p-3 font-mono text-xs leading-relaxed whitespace-pre-wrap break-words" tabIndex={0}>{preview.content || 'Пустой файл'}</pre>}
  </>
  return <div className="flex flex-col items-center gap-3 px-5 py-10 text-center text-sm text-muted">
    <FileQuestion size={36} strokeWidth={1} className="text-faint" />
    <p>{preview.reason || 'Предпросмотр этого формата недоступен'}</p>
    <p className="text-xs text-faint">Можно скачать файл или выбрать его для сессии.</p>
  </div>
}
