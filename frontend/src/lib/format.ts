/** Путь Windows: диск (C:\…) или сетевая папка (\\server\…). */
export const isWindowsPath = (p: string) => /^[a-z]:([\\/]|$)|^[\\/]{2}[^\\/]/i.test(p)

/** Ключ для сравнения путей: Windows не различает регистр, macOS/Linux — различают. */
export const foldPath = (p: string) => (isWindowsPath(p) ? p.toLowerCase() : p)

export function baseName(p: string | null | undefined): string {
  if (!p) return ''
  const parts = p.replace(/[\\/]+$/, '').split(/[\\/]/)
  return parts[parts.length - 1] || p
}

/** Путь относительно папки проекта, если файл внутри неё. */
export function relPath(path: string, cwd: string | null | undefined): string {
  if (!path) return ''
  if (cwd) {
    const norm = (s: string) => s.replace(/\\/g, '/').replace(/\/+$/, '')
    const p = norm(path)
    const c = norm(cwd)
    if (foldPath(p).startsWith(foldPath(c) + '/')) return p.slice(c.length + 1)
  }
  return path
}

export function timeAgo(ms: number | null | undefined): string {
  if (!ms) return ''
  const s = Math.max(0, (Date.now() - ms) / 1000)
  if (s < 60) return 'только что'
  if (s < 3600) return `${Math.floor(s / 60)} мин`
  if (s < 86400) return `${Math.floor(s / 3600)} ч`
  if (s < 86400 * 7) return `${Math.floor(s / 86400)} д`
  return new Date(ms).toLocaleDateString('ru-RU', { day: 'numeric', month: 'short' })
}

/** Время запуска задания: «сегодня в 09:00», «завтра в 09:00» или дата. ts — в секундах. */
export function when(ts: number | null | undefined): string {
  if (!ts) return '—'
  const d = new Date(ts * 1000)
  const now = new Date()
  const tomorrow = new Date(now)
  tomorrow.setDate(now.getDate() + 1)
  const time = d.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' })
  if (d.toDateString() === now.toDateString()) return `сегодня в ${time}`
  if (d.toDateString() === tomorrow.toDateString()) return `завтра в ${time}`
  return d.toLocaleString('ru-RU', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
}

export function duration(ms: number): string {
  const s = Math.round(ms / 1000)
  if (s < 60) return `${s} с`
  const m = Math.floor(s / 60)
  return `${m} мин ${s % 60} с`
}

export function tokens(n: number): string {
  if (n < 1000) return String(n)
  if (n < 1_000_000) return `${(n / 1000).toFixed(n < 10_000 ? 1 : 0)}k`
  return `${(n / 1_000_000).toFixed(1)}M`
}

export function plural(n: number, one: string, few: string, many: string): string {
  const m10 = n % 10
  const m100 = n % 100
  if (m10 === 1 && m100 !== 11) return one
  if (m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14)) return few
  return many
}

export function lineCount(s: string): number {
  if (!s) return 0
  return s.replace(/\n$/, '').split('\n').length
}
