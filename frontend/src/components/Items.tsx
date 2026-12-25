import { AlertTriangle, ChevronRight, ImageIcon, Sparkles } from '../lib/icons'
import { memo, useId, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { splitAttachments } from '../lib/files'
import { skillParts } from '../lib/skill-mentions'
import { duration, plural, tokens } from '../lib/format'
import { FileChip } from './FileChip'
import type { ChatItem } from '../lib/chat-items'
import { CopyButton, Markdown } from './Markdown'
import { openGallery } from '../store'
import { PermissionCard } from './PermissionCard'
import { ToolCard } from './ToolCard'

type Of<K extends ChatItem['kind']> = Extract<ChatItem, { kind: K }>

function ScheduledPrompt({ children }: { children: ReactNode }) {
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
      <div id={id} ref={preview} className={open ? '' : 'line-clamp-2'}>{children}</div>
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

const UserMsg = memo(function UserMsg({ item }: { item: Of<'user'> }) {
  const media = item.media || []
  const { text, files } = splitAttachments(item.text)
  const parts = skillParts(text, item.skillMentions || [], item.engine === 'api' ? '/' : '$').map((part, i) => part.skill
    ? <span key={i} title={part.text} className="inline-flex max-w-full items-center gap-1 rounded-full border border-accent/20 bg-accent/10 px-2 py-px align-baseline text-[0.85em] font-medium leading-4 text-accent">
        <Sparkles size={12} aria-hidden="true" className="shrink-0" />
        <span className="min-w-0 [overflow-wrap:anywhere]">{part.text.slice(1)}</span>
      </span>
    : part.text)
  return (
    <div className={`group flex flex-col items-end gap-1.5 ${item.pending ? 'opacity-60' : ''}`}>
      {media.length > 0 && (
        <div className="flex max-w-[88%] flex-wrap justify-end gap-1.5">
          {media.map((src, i) => (
            <button key={i} onClick={() => openGallery(media.map((m) => ({ src: m })), i)} className="cursor-zoom-in overflow-hidden rounded-xl border border-line">
              <img src={src} alt="" className={`${media.length === 1 ? 'max-h-72 max-w-full' : 'h-28 w-28 object-cover'}`} />
            </button>
          ))}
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
          {item.scheduled ? <ScheduledPrompt>{parts}</ScheduledPrompt> : parts}
        </div>}
        {item.images > media.length && (
          <div className="mt-1 flex items-center gap-1 text-xs text-muted">
            <ImageIcon size={12} /> {item.images - media.length} {plural(item.images - media.length, 'изображение', 'изображения', 'изображений')}
          </div>
        )}
      </div>
      )}
      {!item.pending && text.trim() && <CopyButton text={text} />}
    </div>
  )
})

const AssistantText = memo(function AssistantText({ item }: { item: Of<'text'> }) {
  return (
    <div className="group relative">
      <Markdown text={item.text} className={`text-[15px] ${item.streaming ? 'caret' : ''}`} />
      {!item.streaming && item.text.length > 80 && (
        <CopyButton text={item.text} className="absolute -bottom-6 left-0 opacity-0 transition-opacity group-hover:opacity-100" />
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
      {item.errors?.length ? <span className="text-bad">· {item.errors.join('; ')}</span> : null}
    </div>
  )
}

export function ItemView({ item, sid, cwd, waiting }: { item: ChatItem; sid: string; cwd: string | null; waiting: Set<string> }) {
  switch (item.kind) {
    case 'user':
      return <UserMsg item={item} />
    case 'text':
      return <AssistantText item={item} />
    case 'thinking':
      return <Thinking item={item} />
    case 'tool':
      return <ToolCard item={item} cwd={cwd} waiting={waiting.has(item.id)} />
    case 'permission':
      return <PermissionCard sid={sid} item={item} cwd={cwd} />
    case 'result':
      return <Result item={item} />
    case 'note':
      return <div className="text-xs text-warn">■ {item.text}</div>
    case 'error':
      return (
        <div className="flex items-start gap-2 rounded-lg border border-bad/40 bg-bad/5 px-3 py-2 text-sm text-bad">
          <AlertTriangle size={15} className="mt-0.5 shrink-0" />
          <span className="whitespace-pre-wrap break-words">{item.text}</span>
        </div>
      )
  }
}
