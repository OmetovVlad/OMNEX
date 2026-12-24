import { useMemo, type MouseEvent, type ReactNode } from 'react'
import { openChatPath, useChatPlace } from '../lib/chat-context'
import { isLoopback, linkParts } from '../lib/linkify'
import { onThisPc } from '../lib/pc'
import { openInBrowser } from '../store'

/** Внешняя ссылка. Адрес самого ПК (localhost) с другого устройства открываем во встроенном браузере: он работает на ПК. */
export function ExtLink({ href, children }: { href?: string; children?: ReactNode }) {
  const viaPc = !!href && !onThisPc && isLoopback(href)
  return (
    <a href={href} target="_blank" rel="noreferrer noopener" className="text-link"
      title={viaPc ? 'Адрес на рабочем ПК — откроется во встроенном браузере' : undefined}
      onClick={viaPc ? (e: MouseEvent) => {
        if (e.ctrlKey || e.metaKey || e.shiftKey) return
        e.preventDefault()
        openInBrowser(href)
      } : undefined}>
      {children}
    </a>
  )
}

// Длиннее этого вывод показываем без ссылок: тысячи элементов тормозили бы ленту.
const MAX_TEXT = 200_000

/** Обычный текст, в котором адреса становятся ссылками. strict — только с http(s)://, для кода и вывода команд. */
export function LinkText({ text, strict = false }: { text: string; strict?: boolean }) {
  const parts = useMemo(() => (text.length > MAX_TEXT ? [{ text }] : linkParts(text, strict)), [text, strict])
  return <>{parts.map((part, i) => ('href' in part && part.href ? <ExtLink key={i} href={part.href}>{part.text}</ExtLink> : part.text))}</>
}

/** Путь к файлу в ответе агента. Не button: текст кнопки выпадает из выделения и копирования. */
export function PathLink({ path, children }: { path: string; children?: ReactNode }) {
  const place = useChatPlace()
  const open = () => { void openChatPath(path, place) }
  return (
    <span role="link" tabIndex={0} title={`Открыть в проводнике: ${path}`} className="path-link"
      onClick={() => { if (document.getSelection()?.isCollapsed !== false) open() }}
      onKeyDown={(e) => { if (e.key === 'Enter') open() }}>
      {children}
    </span>
  )
}
