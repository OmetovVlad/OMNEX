import { Check, Copy } from '../lib/icons'
import { memo, useState, type ReactNode } from 'react'
import ReactMarkdown, { defaultUrlTransform } from 'react-markdown'
import rehypeHighlight from 'rehype-highlight'
import remarkGfm from 'remark-gfm'
import { markdownUrl } from '../lib/markdown-paths'
import { openLightbox, toast } from '../store'
import { FileChip } from './FileChip'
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
      className={`rounded-sm p-1 text-faint hover:bg-surface2 hover:text-fg ${className}`}
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(text)
        } catch {
          toast('Не удалось скопировать текст')
          return
        }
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
      <div className="flex items-center justify-between border-b border-line/60 px-3 py-1 text-xs text-faint">
        <span className="font-mono">{lang || 'код'}</span>
        <CopyButton text={code} />
      </div>
      <pre className="overflow-x-auto px-3 py-2.5 font-mono text-[13px] leading-relaxed">{children}</pre>
    </div>
  )
}

export const Markdown = memo(function Markdown({ text, className = '', documentPath, onOpenPath }: { text: string; className?: string; documentPath?: string; onOpenPath?: (path: string) => void }) {
  const local = (url: string) => isLocalPath(url) || /^\\\\/.test(url) || (!!documentPath && url.startsWith('/') && !url.startsWith('//'))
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
        rehypePlugins={[[rehypeHighlight, { detect: false, ignoreMissing: true }]]}
        // пути к файлам на ПК (D:\…) иначе вырезаются как «неизвестный протокол»
        urlTransform={(url) => { const resolved = markdownUrl(url, documentPath); return resolved.local ? resolved.url : defaultUrlTransform(resolved.url) }}
        components={{
          pre: Pre,
          ...(documentPath ? {
            h1: ({ children }: { children?: ReactNode }) => <h1 id={headingId(children)}>{children}</h1>,
            h2: ({ children }: { children?: ReactNode }) => <h2 id={headingId(children)}>{children}</h2>,
            h3: ({ children }: { children?: ReactNode }) => <h3 id={headingId(children)}>{children}</h3>,
            h4: ({ children }: { children?: ReactNode }) => <h4 id={headingId(children)}>{children}</h4>,
            h5: ({ children }: { children?: ReactNode }) => <h5 id={headingId(children)}>{children}</h5>,
            h6: ({ children }: { children?: ReactNode }) => <h6 id={headingId(children)}>{children}</h6>,
          } : {}),
          img: ({ src, alt }) =>
            typeof src === 'string' && local(src) ? (
              <LocalImage src={src} alt={alt} />
            ) : (
              <img src={src as string} alt={alt} onClick={() => openLightbox(src as string)} className="max-h-[70vh] max-w-full cursor-zoom-in rounded-lg border border-line" />
            ),
          // ссылка на файл на ПК открывает его в проводнике
          a: ({ href, children }) =>
            typeof href === 'string' && local(href) ? (
              onOpenPath ? <button type="button" onClick={() => onOpenPath(href)} className="text-accent underline underline-offset-2">{children}</button> : <FileChip path={href} name={textOf(children) || undefined} compact />
            ) : (
              <a href={href} target={documentPath && href?.startsWith('#') ? undefined : '_blank'} rel="noreferrer noopener" onClick={(e) => {
                if (!documentPath || !href?.startsWith('#')) return
                e.preventDefault()
                let id = href.slice(1)
                try { id = decodeURIComponent(id) } catch { /* Use the literal fragment. */ }
                const root = e.currentTarget.closest('.md')
                ;[...(root?.querySelectorAll<HTMLElement>('[id]') || [])].find((node) => node.id === id)?.scrollIntoView({ block: 'start' })
              }}>
                {children}
              </a>
            ),
        }}
      >
        {text}
      </ReactMarkdown>
    </div>
  )
})
