// Раскладка графа коммитов по дорожкам (lanes), как в Fork и GitKraken: коммиты идут в порядке git log,
// у каждого — своя колонка, линии к родителям рисуются по половинкам строк.

export type GraphCommit = { hash: string; parents: string[] }
/** Отрезок внутри строки: x — номер дорожки, y — 0 (верх), 0.5 (точка коммита) или 1 (низ). */
export type GraphSegment = { x1: number; y1: number; x2: number; y2: number; color: number }
export type GraphRow = { col: number; color: number; segments: GraphSegment[]; width: number; merge: boolean }

export const GRAPH_COLORS = ['#4f9cf0', '#e8915f', '#62c08a', '#b98ee6', '#e0b64f', '#ec6f8f', '#45c2c4', '#8f9bff', '#c9a26b', '#9ccf5a']

export function buildGraph(commits: GraphCommit[]): GraphRow[] {
  const lanes: (string | null)[] = []
  const colors: number[] = []
  let next = 0
  const free = () => { const i = lanes.indexOf(null); return i >= 0 ? i : lanes.length }
  const rows: GraphRow[] = []

  for (const commit of commits) {
    const segments: GraphSegment[] = []
    let col = lanes.indexOf(commit.hash)
    const tip = col < 0 // верхушка ветки: сверху к ней ничего не идёт
    if (tip) { col = free(); lanes[col] = commit.hash; colors[col] = next++ }
    const color = colors[col]

    // Верхняя половина: дорожки, ждавшие этот коммит, сходятся в точку; остальные идут насквозь.
    lanes.forEach((hash, i) => {
      if (hash === null || (tip && i === col)) return
      if (hash === commit.hash) segments.push({ x1: i, y1: 0, x2: col, y2: 0.5, color: colors[i] })
      else segments.push({ x1: i, y1: 0, x2: i, y2: 0.5, color: colors[i] })
    })
    const before = lanes.length
    lanes.forEach((hash, i) => { if (hash === commit.hash && i !== col) lanes[i] = null })

    // Нижняя половина: первый родитель продолжает дорожку, остальные (слияние) — свои дорожки.
    const targets: number[] = []
    const [first, ...others] = commit.parents
    if (!first) lanes[col] = null
    else {
      const existing = lanes.indexOf(first)
      if (existing >= 0 && existing !== col) { lanes[col] = null; targets.push(existing) }
      else { lanes[col] = first; targets.push(col) }
    }
    for (const parent of others) {
      let j = lanes.indexOf(parent)
      if (j < 0) { j = free(); lanes[j] = parent; colors[j] = next++ }
      targets.push(j)
    }
    lanes.forEach((hash, i) => {
      if (hash === null || targets.includes(i)) return
      segments.push({ x1: i, y1: 0.5, x2: i, y2: 1, color: colors[i] })
    })
    for (const j of targets) segments.push({ x1: col, y1: 0.5, x2: j, y2: 1, color: j === col ? color : colors[j] })
    while (lanes.length && lanes[lanes.length - 1] === null) lanes.pop()
    rows.push({ col, color, segments, width: Math.max(before, lanes.length, col + 1), merge: commit.parents.length > 1 })
  }
  return rows
}

export type RefBadge = { kind: 'head' | 'local' | 'remote' | 'tag'; name: string; current?: boolean; synced?: boolean }

/**
 * Подписи коммита из %D: «HEAD -> main, origin/main, tag: v1». Локальная ветка, совпадающая
 * со своей удалённой, показывается одной подписью с отметкой «синхронизирована».
 */
export function parseRefs(refs: string[], remotes: string[], upstreams: Record<string, string | null>): RefBadge[] {
  const badges: RefBadge[] = []
  const remoteNames = new Set<string>()
  let current: string | null = null
  for (const ref of refs) {
    if (ref.startsWith('HEAD -> ')) current = ref.slice(8)
  }
  for (const ref of refs) {
    if (ref === 'HEAD') badges.push({ kind: 'head', name: 'HEAD' })
    else if (ref.startsWith('HEAD -> ')) badges.push({ kind: 'local', name: ref.slice(8), current: true })
    else if (ref.startsWith('tag: ')) badges.push({ kind: 'tag', name: ref.slice(5) })
    else if (ref.endsWith('/HEAD')) continue
    else if (remotes.some((r) => ref.startsWith(r + '/'))) remoteNames.add(ref)
    else badges.push({ kind: 'local', name: ref, current: ref === current })
  }
  for (const badge of badges) {
    const upstream = badge.kind === 'local' ? upstreams[badge.name] : null
    if (upstream && remoteNames.has(upstream)) { badge.synced = true; remoteNames.delete(upstream) }
  }
  for (const name of remoteNames) badges.push({ kind: 'remote', name })
  const order = { head: 0, local: 1, remote: 2, tag: 3 }
  return badges.sort((a, b) => (b.current ? 1 : 0) - (a.current ? 1 : 0) || order[a.kind] - order[b.kind])
}

/** Цвет аватара автора — стабильный по почте. */
export function authorColor(key: string) {
  let h = 0
  for (let i = 0; i < key.length; i++) h = (h * 31 + key.charCodeAt(i)) >>> 0
  return GRAPH_COLORS[h % GRAPH_COLORS.length]
}

export function initials(name: string) {
  const parts = name.trim().split(/\s+/).filter(Boolean)
  return ((parts[0]?.[0] || '?') + (parts.length > 1 ? parts[parts.length - 1][0] : '')).toUpperCase()
}
