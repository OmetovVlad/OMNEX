import { foldPath } from './format'

export type Entry = { name: string; path: string; dir: boolean; size: number; mtime: number; hidden: boolean }
export type Listing = { path: string; parent: string | null; allowed?: boolean; entries: Entry[]; truncated: boolean; hidden_count: number; total?: number }
export type Place = { name: string; path: string }
export type Roots = { drives: (Place & { total: number; free: number })[]; places: Place[] }
export type SortKey = 'name' | 'mtime' | 'size' | 'type'

export const pathKey = (path: string) => foldPath(path.replace(/\\/g, '/').replace(/\/+$/, ''))
export const samePath = (a: string, b: string) => pathKey(a) === pathKey(b)
export const pathName = (path: string) => path.replace(/[\\/]+$/, '').split(/[\\/]/).pop() || path
export const parentPath = (path: string) => {
  const clean = path.replace(/[\\/]+$/, '')
  const i = Math.max(clean.lastIndexOf('\\'), clean.lastIndexOf('/'))
  return i < 0 ? path : clean.slice(0, i + 1)
}

export function breadcrumbs(path: string): Place[] {
  const normalized = path.replace(/\\/g, '/')
  const root = normalized.match(/^(?:[a-z]:\/|\/\/[^/]+\/[^/]+\/?|\/)/i)?.[0] || ''
  const windows = path.includes('\\')
  const output = (value: string) => windows ? value.replace(/\//g, '\\') : value
  const items: Place[] = root ? [{ name: root.replace(/\/$/, '') || '/', path: output(root) }] : []
  let acc = root.replace(/\/$/, '')
  for (const part of normalized.slice(root.length).split('/').filter(Boolean)) {
    acc += '/' + part
    items.push({ name: part, path: output(acc) })
  }
  return items
}

export function entryType(entry: Entry) {
  if (entry.dir) return 'Папка'
  const ext = entry.name.match(/\.([^.]+)$/)?.[1].toUpperCase()
  return ext ? `Файл ${ext}` : 'Файл'
}

const collator = new Intl.Collator('ru', { numeric: true, sensitivity: 'base' })
export function sortEntries(entries: Entry[], key: SortKey, descending: boolean) {
  return [...entries].sort((a, b) => {
    if (a.dir !== b.dir) return a.dir ? -1 : 1
    const comparison = key === 'name' ? collator.compare(a.name, b.name)
      : key === 'type' ? collator.compare(entryType(a), entryType(b)) : a[key] - b[key]
    return (comparison || collator.compare(a.name, b.name)) * (descending ? -1 : 1)
  })
}

export function readSaved<T>(key: string, fallback: T): T {
  try { return JSON.parse(localStorage.getItem(key) || 'null') ?? fallback } catch { return fallback }
}
