import { filePath, linkParts, wholeLink, type LinkPart } from './linkify.ts'

// Из дерева hast нужны только эти поля.
type Node = { type: string; value?: string; tagName?: string; properties?: Record<string, unknown>; children?: Node[] }

const text = (value: string): Node => ({ type: 'text', value })
const link = (href: string, children: Node[]): Node => ({ type: 'element', tagName: 'a', properties: { href }, children })
const nodes = (parts: LinkPart[]) => parts.map((part) => part.href ? link(part.href, [text(part.text)]) : text(part.text))
const plain = (node: Node): string => node.value ?? (node.children || []).map(plain).join('')

/**
 * Дополняет ссылки Markdown тем, что агенты пишут обычным текстом: адреса в `коде` и блоках кода,
 * домены без протокола, localhost:порт. Путь к файлу в `коде` помечает data-file — он откроется в проводнике.
 */
export function rehypeLinks({ cwd }: { cwd?: string | null } = {}) {
  const visit = (node: Node, inPre: boolean) => {
    if (!node.children) return
    node.children = node.children.flatMap((child): Node[] => {
      if (child.type === 'text') return nodes(linkParts(child.value || '', inPre))
      if (child.type !== 'element') return [child]
      if (child.tagName === 'a') {
        // Автоссылка забирает и закрывающую кавычку: «https://site.ru» — делим её по нашим правилам.
        const value = plain(child)
        const own = child.children?.length === 1 && child.children[0].type === 'text' && /^(?:https?:\/\/|www\.)/i.test(value)
        const parts = own ? linkParts(value) : []
        return parts.length > 1 && parts[0].href ? nodes(parts) : [child]
      }
      if (child.tagName === 'code' && !inPre) {
        const value = plain(child)
        const href = wholeLink(value)
        if (href) return [link(href, [child])]
        const path = filePath(value, cwd)
        if (path) return [{ type: 'element', tagName: 'span', properties: { dataFile: path }, children: [child] }]
        child.children = nodes(linkParts(value, true))
        return [child]
      }
      visit(child, inPre || child.tagName === 'pre')
      return [child]
    })
  }
  return (tree: Node) => visit(tree, false)
}
