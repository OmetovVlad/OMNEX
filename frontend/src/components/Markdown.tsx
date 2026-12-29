import { Check, Copy } from '../lib/icons'
import { memo, useMemo, useState, type ReactNode } from 'react'
import ReactMarkdown, { defaultUrlTransform, type Components } from 'react-markdown'
import rehypeHighlight from 'rehype-highlight'
import remarkGfm from 'remark-gfm'
import { useChatPlace } from '../lib/chat-context'
import { copyText } from '../lib/clipboard'
import { wholeLink, withoutLine } from '../lib/linkify'
import { markdownUrl } from '../lib/markdown-paths'
import { rehypeLinks } from '../lib/rehype-links'
import { openLightbox, toast } from '../store'
import { FileChip } from './FileChip'
import { ExtLink, PathLink } from './Links'
import { isLocalPath, LocalImage } from './LocalImage'

function textOf(node: ReactNode): string {
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  if (Array.isArray(node)) return node.map(textOf).join('')
  if (node && typeof node === 'object' && 'props' in node) return textOf((node as any).props.children)
  return ''
}

export function CopyButton({ text, className = '' }: { text: string; className?: string }) {
  const [done, setDone] = useState(false)
  return (
    <button
      type="button"
      title={done ? 'Скопировано' : 'Скопировать'}
      aria-label={done ? 'Скопировано' : 'Скопировать'}
      className={`rounded-sm p-1 text-faint hover:bg-surface2 hover:text-fg pointer-coarse:p-2.5 ${className}`}
      onClick={async () => {
        if (!await copyText(text)) return toast('Не удалось скопировать текст')
        setDone(true)
        setTimeout(() => setDone(false), 1200)
      }}
    >
      {done ? <Check size={14} className="text-ok" /> : <Copy size={14} />}
    </button>
  )
}

function Pre({ children }: { children?: ReactNode }) {
  const child: any = Array.isArray(children) ? children[0] : children
  const lang = /language-(\w+)/.exec(child?.props?.className || '')?.[1]
  const code = textOf(child?.props?.children).replace(/\n$/, '')
  return (
    <div className="group my-3 overflow-hidden rounded-lg border border-line bg-code">
      <div className="flex items-center justify-between border-b border-line/60 px-3 py-1 text-xs text-faint pointer-coarse:py-0 pointer-coarse:pr-1">
        <span className="font-mono">{lang || 'код'}</span>
        <CopyButton text={code} />
      </div>
      <pre className="overflow-x-auto px-3 py-2.5 font-mono text-[13px] leading-relaxed">{children}</pre>
    </div>
  )
}

/** Длинный текст не сжимаем до столбика по слову в строке; адрес или путь длиннее колонки можно переносить в любом месте. */
function cellClass(children: ReactNode) {
  const text = textOf(children)
  if (/\S{25}/.test(text)) return 'cell-wide cell-break'
  return text.length > 40 ? 'cell-wide' : undefined
}

export const Markdown = memo(function Markdown({ text, className = '', documentPath, onOpenPath }: { text: string; className?: string; documentPath?: string; onOpenPath?: (path: string) => void }) {
  const cwd = useChatPlace()?.cwd ?? null
  // относительные ссылки: в документе — от его папки, в чате — от папки чата
  const base = documentPath || (cwd ? `${cwd.replace(/[\\/]+$/, '')}/.` : undefined)
  // Компоненты создаём один раз: новые на каждой порции ответа пересоздавали бы ссылки и заново грузили картинки.
  const components = useMemo((): Components => {
    const local = (url: string) => isLocalPath(url) || /^\\\\/.test(url) || (!!base && url.startsWith('/') && !url.startsWith('//'))
    return {
      pre: Pre,
      th: ({ node: _node, children, ...props }) => <th {...props} className={cellClass(children)}>{children}</th>,
      td: ({ node: _node, children, ...props }) => <td {...props} className={cellClass(children)}>{children}</td>,
      img: ({ src, alt }) => {
        if (typeof src !== 'string' || !src) return <>{alt}</> // адрес вырезан как небезопасный
        return local(src)
          ? <LocalImage src={src} alt={alt} />
          : <img src={src} alt={alt} onClick={() => openLightbox(src)} className="max-h-[70vh] max-w-full cursor-zoom-in rounded-lg border border-line" />
      },
      // путь к файлу, найденный в `коде` (rehypeLinks)
      span: ({ node: _node, children, ...props }) => {
        const path = (props as Record<string, unknown>)['data-file']
        if (typeof path !== 'string') return <span {...props}>{children}</span>
        return <PathLink path={path}>{children}</PathLink>
      },
      // ссылка на файл на ПК открывает его в проводнике
      a: ({ href, children }) => {
        if (typeof href === 'string' && local(href)) {
          const path = withoutLine(href)
          return onOpenPath
            ? <button type="button" onClick={() => onOpenPath(path)} className="text-link">{children}</button>
            : <FileChip path={path} name={textOf(children) || undefined} compact />
        }
        if (!documentPath || !href?.startsWith('#')) return <ExtLink href={href}>{children}</ExtLink>
        return (
          <a href={href} onClick={(e) => {
            e.preventDefault()
            let id = href.slice(1)
            try { id = decodeURIComponent(id) } catch { /* Use the literal fragment. */ }
            const root = e.currentTarget.closest('.md')
            ;[...(root?.querySelectorAll<HTMLElement>('[id]') || [])].find((node) => node.id === id)?.scrollIntoView({ block: 'start' })
          }}>
            {children}
          </a>
        )
      },
    }
  }, [base, documentPath, onOpenPath])
  const headingIds = new Map<string, number>()
  const headingId = (children: ReactNode) => {
    const slug = textOf(children).toLowerCase().replace(/[^\p{L}\p{N}\s_-]/gu, '').trim().replace(/\s+/g, '-')
    const count = headingIds.get(slug) || 0
    headingIds.set(slug, count + 1)
    return count ? `${slug}-${count}` : slug
  }
  return (
    <div className={`md ${className}`}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={[[rehypeHighlight, { detect: false, ignoreMissing: true }], [rehypeLinks, { cwd }]]}
        // пути к файлам на ПК (D:\…) иначе вырезаются как «неизвестный протокол»
        urlTransform={(url) => {
          // «[сайт](ya.ru)» без протокола — адрес, а не файл рядом
          const site = documentPath ? null : wholeLink(url)
          if (site) return defaultUrlTransform(site)
          const resolved = markdownUrl(url, base)
          return resolved.local ? resolved.url : defaultUrlTransform(resolved.url)
        }}
        components={documentPath ? {
          ...components,
          h1: ({ children }) => <h1 id={headingId(children)}>{children}</h1>,
          h2: ({ children }) => <h2 id={headingId(children)}>{children}</h2>,
          h3: ({ children }) => <h3 id={headingId(children)}>{children}</h3>,
          h4: ({ children }) => <h4 id={headingId(children)}>{children}</h4>,
          h5: ({ children }) => <h5 id={headingId(children)}>{children}</h5>,
          h6: ({ children }) => <h6 id={headingId(children)}>{children}</h6>,
        } : components}
      >
        {text}
      </ReactMarkdown>
    </div>
  )
})
