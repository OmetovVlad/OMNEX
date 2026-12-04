import { MessageSquare } from '../lib/icons'

/** Устойчивый номер цвета 1–6 по имени проекта. */
function hue(name: string) {
  let h = 0
  for (const ch of name) h = (h * 31 + ch.charCodeAt(0)) >>> 0
  return (h % 6) + 1
}

/** Буквенный аватар проекта в духе herdr: первая буква на пастельном квадрате. Без папки — значок чата. */
export function ProjectAvatar({ name, size = 18, className = '' }: { name: string | null; size?: number; className?: string }) {
  const box = { width: size, height: size, borderRadius: Math.round(size * 0.28) }
  if (!name) {
    return <span aria-hidden="true" style={box} className={`inline-flex shrink-0 items-center justify-center bg-surface2 text-muted ${className}`}><MessageSquare size={Math.round(size * 0.6)} /></span>
  }
  const letter = (name.match(/[\p{L}\p{N}]/u)?.[0] || '?').toUpperCase()
  return (
    <span aria-hidden="true" style={{ ...box, background: `var(--avatar-${hue(name)})`, fontSize: Math.round(size * 0.58) }}
      className={`inline-flex shrink-0 items-center justify-center font-semibold leading-none text-[var(--avatar-fg)] ${className}`}>
      {letter}
    </span>
  )
}
