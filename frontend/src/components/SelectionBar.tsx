import { useEffect, useState, type RefObject } from 'react'
import { copyText } from '../lib/clipboard'
import { insertIntoComposer } from '../lib/composer-insert'
import { Copy, MessageSquarePlus } from '../lib/icons'
import { selectedText } from '../lib/selection'
import { toast } from '../store'

const BUTTON = 'flex items-center gap-1.5 px-3 py-2 text-xs text-muted hover:bg-surface2 hover:text-fg pointer-coarse:py-2.5'

/**
 * Действия с текстом, выделенным в ленте. Стоит над полем ввода, а не у выделения:
 * там на телефоне системное меню и маркеры.
 */
export function SelectionBar({ feed, sid }: { feed: RefObject<HTMLElement | null>; sid: string }) {
  const [text, setText] = useState('')
  useEffect(() => {
    let timer: number | undefined
    // Пауза нужна и при исчезновении: на iOS касание кнопки сначала снимает выделение и только потом даёт click.
    const update = () => {
      clearTimeout(timer)
      timer = window.setTimeout(() => setText(selectedText(feed.current).trim()), 250)
    }
    document.addEventListener('selectionchange', update)
    return () => { clearTimeout(timer); document.removeEventListener('selectionchange', update) }
  }, [feed])
  if (!text) return null

  const done = () => { document.getSelection()?.removeAllRanges(); setText('') }
  return (
    <div role="toolbar" aria-label="Выделенный текст" onMouseDown={(e) => e.preventDefault()}
      className="pointer-events-auto flex shrink-0 overflow-hidden rounded-full border border-line bg-surface whitespace-nowrap shadow-lg">
      <button type="button" className={`${BUTTON} pl-3.5`} onClick={() => {
        done()
        insertIntoComposer(sid, `${text.split('\n').map((line) => `> ${line}`.trimEnd()).join('\n')}\n\n`, true)
      }}>
        <MessageSquarePlus size={14} /> Цитировать
      </button>
      <button type="button" className={`${BUTTON} border-l border-line pr-3.5`} onClick={async () => {
        toast(await copyText(text) ? 'Скопировано' : 'Не удалось скопировать текст')
        done()
      }}>
        <Copy size={14} /> Копировать
      </button>
    </div>
  )
}
