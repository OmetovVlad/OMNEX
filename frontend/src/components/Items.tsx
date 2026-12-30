import { AlertTriangle, ChevronRight, Clock, ImageIcon, Pencil, Sparkles } from '../lib/icons'
import { memo, useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { insertIntoComposer } from '../lib/composer-insert'
import { splitAttachments } from '../lib/files'
import { skillParts } from '../lib/skill-mentions'
import { duration, plural, tokens } from '../lib/format'
import { useTextWhileSelected } from '../lib/selection'
import { loadMedia, OMNEX_MEDIA } from '../lib/chat-media'
import { FileChip } from './FileChip'
import type { ChatItem } from '../lib/chat-items'
import { LinkText } from './Links'
import { CopyButton, Markdown } from './Markdown'
import { cancelQueued, openGallery, requestChatMedia, sendQueuedNow, useStore } from '../store'
import { PermissionCard } from './PermissionCard'
import { ToolCard } from './ToolCard'

type Of<K extends ChatItem['kind']> = Extract<ChatItem, { kind: K }>

/** Длинное сообщение показываем началом: вставленный лог иначе занимает десяток экранов. */
function Clamped({ lines, children }: { lines: 'line-clamp-2' | 'line-clamp-12'; children: ReactNode }) {
  const [open, setOpen] = useState(false)
  const [clipped, setClipped] = useState(false)
  const preview = useRef<HTMLDivElement>(null)
  const id = useId()
  useLayoutEffect(() => {
    const el = preview.current
    if (open || !el) return
    const observer = new ResizeObserver(() => setClipped(el.scrollHeight > el.clientHeight + 1))
    observer.observe(el)
    return () => observer.disconnect()
  }, [open, children])
  return (
    <>
      <div id={id} ref={preview} className={open ? '' : lines}>{children}</div>
      {(open || clipped) && (
        <button type="button" aria-controls={id} aria-expanded={open} onClick={() => setOpen(!open)}
          className="mt-1 flex min-h-7 items-center gap-1 text-[13px] font-medium text-muted hover:text-fg">
          {open ? 'Свернуть' : 'Показать ещё'}
          <ChevronRight size={13} aria-hidden="true" className={open ? '-rotate-90' : 'rotate-90'} />
        </button>
      )}
    </>
  )
}

const isLong = (text: string) => text.length > 1200 || text.split('\n').length > 18

const EMPTY_MEDIA: readonly string[] = []

/** Разрешает маркеры 'omnex-media:<хеш>' в настоящие src по мере монтирования: кеш, затем
 *  WS-запрос (дедупликация и гейт подписки внутри loadMedia). Обычные url и data остаются
 *  как есть — маркер никогда не попадает ни в img, ни в галерею: до загрузки заглушка.
 *  Значения привязаны к самому ключу: при смене набора картинок старый src не показывается. */
function useResolvedMedia(sid: string, media: readonly string[]): (string | null)[] {
  const conn = useStore((s) => s.conn) // после переподключения повторяем попытки загрузки
  const [resolved, setResolved] = useState<Record<string, string>>({})
  useEffect(() => {
    let alive = true
    const releases: (() => void)[] = []
    for (const m of media) {
      if (!m.startsWith(OMNEX_MEDIA)) continue
      const { promise, release } = loadMedia(sid, m, () => requestChatMedia(sid, m))
      releases.push(release)
      void promise.then((src) => {
        if (!alive || !src) return // неудачи молча ждём повтора по следующему snapshot
        setResolved((prev) => prev[m] === src ? prev : { ...prev, [m]: src })
      })
    }
    return () => { alive = false; for (const rel of releases) rel() }
  }, [sid, media, conn])
  return media.map((m) => m.startsWith(OMNEX_MEDIA) ? resolved[m] ?? null : m)
}

const UserMsg = memo(function UserMsg({ item, sid }: { item: Of<'user'>; sid: string }) {
  const media = item.media || EMPTY_MEDIA // стабильная ссылка: эффект не пересоздаётся зря
  const sources = useResolvedMedia(sid, media)
  // Галерея получает только загруженные src; индекс считается среди них, порядок сохраняется.
  const gallery: { src: string }[] = []
  const galleryIndex = sources.map((src) => {
    if (!src) return -1
    const at = gallery.length
    gallery.push({ src })
    return at
  })
  const { text, files } = splitAttachments(item.text)
  const parts = skillParts(text, item.skillMentions || [], item.engine === 'api' ? '/' : '$').map((part, i) => part.skill
    ? <span key={i} title={part.text} className="inline-flex max-w-full items-center gap-1 rounded-full border border-accent/20 bg-accent/10 px-2 py-px align-baseline text-[0.85em] font-medium leading-4 text-accent">
        <Sparkles size={12} aria-hidden="true" className="shrink-0" />
        <span className="min-w-0 [overflow-wrap:anywhere]">{part.text.slice(1)}</span>
      </span>
    : <LinkText key={i} text={part.text} />)
  const queued = !item.pending && !!item.queued && !item.cancelled
  const cancelled = !item.pending && !!item.cancelled
  return (
    <div className={`group flex flex-col items-end gap-1.5 ${item.pending || cancelled ? 'opacity-60' : ''}`}>
      {media.length > 0 && (
        <div className="flex max-w-[88%] flex-wrap justify-end gap-1.5">
          {media.map((_src, i) => {
            const src = sources[i]
            const size = media.length === 1 ? 'max-h-72 max-w-full' : 'h-28 w-28 object-cover'
            const at = galleryIndex[i]
            return (
              <button key={i} disabled={!src} onClick={() => { if (at >= 0) openGallery(gallery, at) }}
                className={`overflow-hidden rounded-xl border border-line ${src ? 'cursor-zoom-in' : ''}`}>
                {src
                  ? <img src={src} alt="" className={size} />
                  : <span aria-hidden="true" className={`shimmer block rounded-lg bg-surface2 ${media.length === 1 ? 'h-40 w-56' : 'h-28 w-28'}`} />}
              </button>
            )
          })}
        </div>
      )}
      {files.length > 0 && (
        <div className="flex max-w-[88%] flex-col items-end gap-1.5">
          {files.map((f, i) => <FileChip key={i} path={f.path} name={f.name} size={f.size} />)}
        </div>
      )}
      {(text || media.length < item.images) && (
      <div className="max-w-[88%] rounded-2xl rounded-br-md bg-surface2 px-4 py-2.5 text-[15px] leading-relaxed">
        {text && <div className="whitespace-pre-wrap break-words">
          {item.scheduled ? <Clamped lines="line-clamp-2">{parts}</Clamped> : isLong(text) ? <Clamped lines="line-clamp-12">{parts}</Clamped> : parts}
        </div>}
        {item.images > media.length && (
          <div className="mt-1 flex items-center gap-1 text-xs text-muted">
            <ImageIcon size={12} /> {item.images - media.length} {plural(item.images - media.length, 'изображение', 'изображения', 'изображений')}
          </div>
        )}
      </div>
      )}
      {queued && (
        <div className="flex max-w-[88%] flex-wrap items-center justify-end gap-1.5 text-[11px]">
          <span className="flex items-center gap-1 text-faint"><Clock size={12} /> В очереди</span>
          <button type="button" onClick={() => sendQueuedNow(sid, item.id)} title="Прервать текущий ответ и отправить это сообщение сейчас"
            className="rounded-full border border-line px-2 py-0.5 text-accent hover:bg-surface2 pointer-coarse:px-3 pointer-coarse:py-1.5">
            Отправить сразу
          </button>
          <button type="button" onClick={() => cancelQueued(sid, item.id)} title="Убрать сообщение из очереди"
            className="rounded-full border border-line px-2 py-0.5 text-muted hover:border-bad/50 hover:text-bad pointer-coarse:px-3 pointer-coarse:py-1.5">
            Отменить
          </button>
        </div>
      )}
      {cancelled && <span className="text-[11px] text-faint">Отменено</span>}
      {!item.pending && text.trim() && (
        <div className="flex items-center gap-0.5">
          <button type="button" title="Вставить в поле ввода" aria-label="Вставить в поле ввода" onClick={() => insertIntoComposer(sid, text, true)}
            className="rounded-sm p-1 text-faint hover:bg-surface2 hover:text-fg pointer-coarse:p-2.5">
            <Pencil size={14} />
          </button>
          <CopyButton text={text} />
        </div>
      )}
    </div>
  )
})

const AssistantText = memo(function AssistantText({ item, final }: { item: Of<'text'>; final: boolean }) {
  const box = useRef<HTMLDivElement>(null)
  const text = useTextWhileSelected(box, item.text, !!item.streaming)
  return (
    <div ref={box} className="group relative">
      <Markdown text={text} className={`text-[15px] ${item.streaming ? 'caret' : ''}`} />
      {/* наведения на телефоне нет: там кнопка видна всегда, но только под итоговым ответом */}
      {!item.streaming && item.text.length > 80 && (
        <CopyButton text={item.text} className={`absolute right-0 -bottom-6 opacity-0 transition-opacity group-hover:opacity-100 focus-visible:opacity-100 ${final ? 'pointer-coarse:static pointer-coarse:mt-1 pointer-coarse:-mb-2 pointer-coarse:-ml-2.5 pointer-coarse:block pointer-coarse:opacity-100' : 'pointer-coarse:hidden'}`} />
      )}
    </div>
  )
})

function Thinking({ item }: { item: Of<'thinking'> }) {
  // Пока идёт поток — развёрнуто по умолчанию; выбор пользователя (свернуть/развернуть) главнее.
  const [chosen, setChosen] = useState<boolean | null>(null)
  const open = chosen ?? !!item.streaming
  if (!item.text.trim()) {
    return item.streaming ? <div className="shimmer text-sm italic">Размышляю…</div> : null
  }
  return (
    <div className="text-sm">
      <button aria-expanded={open} className="flex items-center gap-1 text-[13px] text-faint hover:text-muted" onClick={() => setChosen(!open)}>
        {item.streaming ? <span className="shimmer">Размышляю…</span> : 'Размышления'}
        <ChevronRight size={13} className={`transition-transform ${open ? 'rotate-90' : ''}`} />
      </button>
      {open && (
        <div className="mt-2 border-t border-line pt-2 text-muted">
          <Markdown text={item.text} />
        </div>
      )}
    </div>
  )
}

function Result({ item }: { item: Of<'result'> }) {
  const u = item.usage || {}
  const out = u.output_tokens || 0
  const inp = (u.input_tokens || 0) + (u.cache_read_input_tokens || 0) + (u.cache_creation_input_tokens || 0)
  const stopped = item.subtype === 'error_during_execution'
  return (
    <div className="meta flex flex-wrap items-center gap-x-2">
      <span className={item.is_error && !stopped ? 'text-bad' : stopped ? 'text-warn' : 'text-ok'}>
        {item.is_error && !stopped ? '✗ Ошибка' : stopped ? '■ Остановлено' : '✓ Готово'}
      </span>
      <span>· {duration(item.duration_ms)}</span>
      <span>· {item.num_turns} {plural(item.num_turns, 'ход', 'хода', 'ходов')}</span>
      {(inp > 0 || out > 0) && <span title="Токены: контекст / ответ">· ↑{tokens(inp)} ↓{tokens(out)}</span>}
      {item.errors?.length ? <span className="text-bad">· <LinkText text={item.errors.join('; ')} /></span> : null}
    </div>
  )
}

/** final — итоговый ответ хода, а не промежуточная реплика. */
export function ItemView({ item, sid, cwd, waiting, final = false }: { item: ChatItem; sid: string; cwd: string | null; waiting: Set<string>; final?: boolean }) {
  switch (item.kind) {
    case 'user':
      return <UserMsg item={item} sid={sid} />
    case 'text':
      return <AssistantText item={item} final={final} />
    case 'thinking':
      return <Thinking item={item} />
    case 'tool':
      return <ToolCard item={item} cwd={cwd} waiting={waiting.has(item.id)} />
    case 'permission':
      return <PermissionCard sid={sid} item={item} cwd={cwd} />
    case 'result':
      return <Result item={item} />
    case 'note':
      return <div className="text-xs text-warn">■ <LinkText text={item.text} /></div>
    case 'error':
      return (
        <div className="flex items-start gap-2 rounded-lg border border-bad/40 bg-bad/5 px-3 py-2 text-sm text-bad">
          <AlertTriangle size={15} className="mt-0.5 shrink-0" />
          <span className="min-w-0 whitespace-pre-wrap break-words"><LinkText text={item.text} /></span>
        </div>
      )
  }
}
