import { AlertTriangle, Download, FileText, FolderOpen, Loader2, Play } from '../lib/icons'
import { lazy, memo, Suspense, useState } from 'react'
import { downloadFile, fileSize } from '../lib/files'
import { plural } from '../lib/format'
import { sendError, sentFiles, type SentFile } from '../lib/sent-files'
import type { Item } from '../types'
import { openFiles, toast } from '../store'
import { useLocalFile } from '../lib/local-file'
import { LocalImage } from './LocalImage'
import { Markdown } from './Markdown'

type Tool = Extract<Item, { kind: 'tool' }>

// Swiper грузится отдельным чанком, только когда в чате есть несколько картинок.
const ImageGallery = lazy(() => import('./ImageGallery'))

function DownloadButton({ file }: { file: SentFile }) {
  return (
    <button
      type="button"
      title={`Скачать ${file.name}`}
      aria-label={`Скачать ${file.name}`}
      onClick={() => downloadFile(file.path).catch((e) => toast(e.message))}
      className="shrink-0 rounded-sm p-1.5 text-faint hover:bg-surface2 hover:text-fg"
    >
      <Download size={15} />
    </button>
  )
}

/** Подпись под картинкой или плеером: имя, размер, скачать. */
function Footer({ file, className = '' }: { file: SentFile; className?: string }) {
  return (
    <div className={`flex min-w-0 items-center gap-1 text-xs text-faint ${className}`}>
      <span className="min-w-0 truncate" title={file.name}>{file.name}</span>
      <span className="shrink-0">· {fileSize(file.size)}</span>
      <DownloadButton file={file} />
    </div>
  )
}

/** Видео и аудио грузятся по нажатию: файл до 50 МБ не стоит тянуть при каждом открытии чата. */
function Player({ file }: { file: SentFile }) {
  const [play, setPlay] = useState(false)
  const { url, error } = useLocalFile(play ? file.path : null)
  const video = file.kind === 'video'
  if (error) {
    return (
      <div className="flex w-full max-w-md items-center gap-2 rounded-lg border border-line px-3 py-2.5 text-sm text-faint">
        <AlertTriangle size={15} className="shrink-0" /> Не удалось загрузить {video ? 'видео' : 'аудио'}
      </div>
    )
  }
  if (!play || !url) {
    return (
      <button
        type="button"
        disabled={play}
        onClick={() => setPlay(true)}
        className={`flex items-center justify-center gap-2 rounded-lg border border-line bg-surface2 text-sm text-muted hover:text-fg disabled:cursor-wait ${video ? 'aspect-video w-full max-w-md' : 'w-full max-w-md px-3 py-2.5'}`}
      >
        {play ? <Loader2 size={18} className="animate-spin" /> : <Play size={18} className="text-accent" />}
        {play ? 'Загружаю…' : video ? 'Смотреть видео' : 'Слушать'}
      </button>
    )
  }
  return video
    ? <video src={url} controls autoPlay playsInline className="max-h-[70vh] w-full max-w-md rounded-lg border border-line bg-black" />
    : <audio src={url} controls autoPlay className="w-full max-w-md" />
}

function FileCard({ file }: { file: SentFile }) {
  return (
    <div className="flex w-full max-w-md items-center gap-3 rounded-lg border border-line bg-surface px-3 py-2">
      <FileText size={20} className="shrink-0 text-accent" />
      <div className="min-w-0 flex-1">
        <div className="truncate text-sm" title={file.name}>{file.name}</div>
        <div className="text-xs text-faint">{fileSize(file.size)}</div>
      </div>
      <DownloadButton file={file} />
      <button
        type="button"
        title="Показать в проводнике"
        aria-label={`Показать ${file.name} в проводнике`}
        onClick={() => openFiles(file.source || file.path)}
        className="shrink-0 rounded-sm p-1.5 text-faint hover:bg-surface2 hover:text-fg"
      >
        <FolderOpen size={15} />
      </button>
    </div>
  )
}

/** Файлы, которые агент прислал в чат инструментом send_files: картинки сразу видны, остальное — карточками. */
export const SentFiles = memo(function SentFiles({ item }: { item: Tool }) {
  const asked = Array.isArray(item.input?.paths) ? item.input.paths.length : 0
  if (!item.result) {
    return (
      <div className="flex items-center gap-2 text-sm text-muted">
        <Loader2 size={14} className="animate-spin" /> Отправляю {asked > 1 ? `${asked} ${plural(asked, 'файл', 'файла', 'файлов')}` : 'файл'}…
      </div>
    )
  }
  const sent = sentFiles(item.result)
  if (!sent) {
    return (
      <div className="flex items-start gap-2 rounded-lg border border-bad/40 bg-bad/5 px-3 py-2 text-sm text-bad">
        <AlertTriangle size={15} className="mt-0.5 shrink-0" />
        <span className="whitespace-pre-wrap break-words">Не удалось отправить файлы: {item.result.is_error ? sendError(item.result) : 'непонятный ответ'}</span>
      </div>
    )
  }
  const images = sent.files.filter((f) => f.kind === 'image')
  const media = sent.files.filter((f) => f.kind === 'video' || f.kind === 'audio')
  const others = sent.files.filter((f) => f.kind === 'file')
  const caption = sent.caption || (typeof item.input?.caption === 'string' ? item.input.caption : '')
  return (
    <div className="space-y-2" data-sent-files>
      {caption && <Markdown text={caption} className="text-[15px]" />}
      {images.length === 1 && (
        <div className="space-y-1">
          <LocalImage src={images[0].path} alt={images[0].name} download={images[0].path} />
          <Footer file={images[0]} />
        </div>
      )}
      {images.length > 1 && (
        <Suspense fallback={<div className="h-[min(56vh,420px)] w-full max-w-xl animate-pulse rounded-lg bg-surface2" />}>
          <ImageGallery files={images} footer={(f) => <Footer file={f} />} />
        </Suspense>
      )}
      {media.map((f) => (
        <div key={f.path} className="space-y-1">
          <Player file={f} />
          <Footer file={f} className="max-w-md" />
        </div>
      ))}
      {others.map((f) => <FileCard key={f.path} file={f} />)}
    </div>
  )
})
