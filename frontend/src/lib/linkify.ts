export type LinkPart = { text: string; href?: string }

// Адрес обрывается на пробеле, кавычках, «ёлочках», тире, обратной косой и управляющих символах (цвета терминала).
const STOP = '\\s\\u0000-\\u001f<>"\'`«»“”„‘’…—\\\\|'
// «site.ru/.su/.com» — перечисление зон, а не путь
const TAIL = `(?:[/?#](?!\\.(?!well-known))[^${STOP}]{0,4000})?`
// Длины ограничены, как в DNS: иначе на base64 и минифицированном коде поиск занимал бы квадратичное время.
const LABELS = '(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\\.){1,8}'
// Эти зоны узнаём и без протокола. README.md, main.py, run.sh — тоже «домены», поэтому список закрытый.
const ZONES = 'com|ru|org|net|su|io|dev|ai|club|ink'
// А эти похожи на поля в коде (item.link, self.app) — принимаем только с портом или путём.
const WEAK_ZONES = 'app|me|info|link|pro|site|online|store|tech|xyz|tv|co|uk|de|eu|gg|cc|at|space|shop|page|cloud'
const URL_ONLY = `[hH][tT][tT][pP][sS]?://[^${STOP}]{1,4000}`
const ANY = [
  URL_ONLY,
  `(?:www\\.${LABELS}[A-Za-z]{2,}|${LABELS}(?:${ZONES})|(?:[\\p{L}\\p{N}-]{1,63}\\.){1,8}рф)(?![\\p{L}\\p{N}_-]|\\.[\\p{L}\\p{N}])(?::\\d{2,5})?${TAIL}`,
  `${LABELS}(?:${WEAK_ZONES})(?=:\\d{2}|/)(?::\\d{2,5})?${TAIL}`,
  `(?:localhost|\\d{1,3}(?:\\.\\d{1,3}){3}):\\d{2,5}(?!\\d)${TAIL}`,
].join('|')

const HAS_PROTOCOL = /^https?:\/\//i
const PAIRS: Record<string, string> = { ')': '(', ']': '[', '}': '{' }

/** Знаки препинания и лишние скобки в конце адреса относятся к предложению, а не к ссылке. */
function trimTail(url: string): string {
  // «[https://a.ru](https://a.ru)» в обычном тексте: берём только первую часть
  const markdown = url.indexOf('](')
  let end = markdown < 0 ? url.length : markdown
  for (; end > 0; end--) {
    const ch = url[end - 1]
    if ('.,:;!?*'.includes(ch)) continue
    const open = PAIRS[ch]
    if (!open) break
    const body = url.slice(0, end)
    if (body.split(open).length >= body.split(ch).length) break
  }
  return url.slice(0, end)
}

function hrefOf(url: string, before: string): string | null {
  if (!HAS_PROTOCOL.test(url)) {
    // хвост почты, пути или имени: me@ya.ru, src/ya.ru
    if (/[\p{L}\p{N}_@/\\.$-]/u.test(before)) return null
    // имена пакетов: com.example.dev, org.telegram.io
    if (/^(?:com|org|net|ru|io)\./.test(url) && !/[/:]/.test(url)) return null
  }
  const href = HAS_PROTOCOL.test(url) ? url : `${/^(?:localhost|[\d.]+):/.test(url) ? 'http' : 'https'}://${url}`
  if (!/^https?:\/\/[\p{L}\p{N}[]/iu.test(href)) return null // https://$HOST/…
  try { new URL(href) } catch { return null }
  return href
}

/**
 * Делит текст на обычные куски и ссылки. strict — только адреса с http(s)://:
 * для кода и вывода команд, где имена вида foo.io почти всегда не сайты.
 */
export function linkParts(text: string, strict = false): LinkPart[] {
  const parts: LinkPart[] = []
  const search = new RegExp(strict ? URL_ONLY : ANY, 'gu')
  let end = 0
  for (let match = search.exec(text); match; match = search.exec(text)) {
    const url = trimTail(match[0])
    // отрезанный хвост просматриваем заново: в нём может быть следующая ссылка
    search.lastIndex = match.index + Math.max(1, url.length)
    const href = hrefOf(url, text.slice(0, match.index).slice(-1))
    if (!href) continue
    if (match.index > end) parts.push({ text: text.slice(end, match.index) })
    parts.push({ text: url, href })
    end = match.index + url.length
  }
  if (end < text.length) parts.push({ text: text.slice(end) })
  return parts
}

/** Весь текст — одна ссылка: её адрес, иначе null. */
export function wholeLink(text: string): string | null {
  const parts = linkParts(text.trim())
  return parts.length === 1 && parts[0].href || null
}

/** Адрес самого ПК: на телефоне и другом компьютере он не откроется. */
export function isLoopback(href: string): boolean {
  try { return /^(?:localhost|127(?:\.\d+){3}|0\.0\.0\.0|\[::1\])$/.test(new URL(href).hostname) } catch { return false }
}

/** Номер строки в конце пути (Chat.tsx:42, main.py:10-20, a.ts#L5) проводнику не нужен. */
export const withoutLine = (path: string) => path.replace(/(?::\d+(?:[:-]\d+)?|#L\d+(?:-L?\d+)?)$/, '')

const ABSOLUTE = /^(?:[a-z]:[\\/]|~[\\/]|\\\\[^\\]+\\|\/[c-h]\/)/i
const RELATIVE = /^(?:[\p{L}\p{N}_.@()[\]+-]+[\\/])+[\p{L}\p{N}_.@()[\]+-]*\.[A-Za-z][A-Za-z0-9]{0,7}$/u

/** Путь к файлу, если весь текст в `коде` на него похож. Относительные пути понимаем только с папкой чата. */
export function filePath(text: string, cwd?: string | null): string | null {
  const path = withoutLine(text.trim())
  if (/[\n*?"<>|…]|\.{3}/.test(path)) return null // шаблон или пример, а не настоящий путь
  if (ABSOLUTE.test(path)) return / -/.test(path) ? null : path // «D:\python.exe -m app» — команда
  if (!cwd) return null
  if (path.startsWith('/')) return path.startsWith(`${cwd.replace(/\/+$/, '')}/`) ? path : null
  return RELATIVE.test(path) ? path : null
}
