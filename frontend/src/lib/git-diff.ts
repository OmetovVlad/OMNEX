// Разбор unified diff с номерами строк и сборка частичного патча — для подготовки к коммиту
// отдельных блоков (hunk) и строк, как в Fork. Без обращений к серверу: только строки.

export type DiffLine = {
  type: 'add' | 'del' | 'ctx'
  text: string
  old: number | null // номер строки в старой версии
  new: number | null // номер строки в новой версии
  noEol?: boolean // за строкой «\ No newline at end of file»
}
export type DiffHunk = { header: string; section: string; oldStart: number; newStart: number; lines: DiffLine[] }
export type DiffFile = {
  path: string; oldPath: string | null; header: string[]; hunks: DiffHunk[]
  binary: boolean; added: number; removed: number; isNew: boolean; isDeleted: boolean; modeOnly: boolean
}

const unquote = (value: string) => {
  if (!(value.startsWith('"') && value.endsWith('"'))) return value
  // git экранирует не-ASCII как \320\277 (октеты UTF-8), если не выключен core.quotepath
  const bytes: number[] = []
  const body = value.slice(1, -1)
  for (let i = 0; i < body.length; i++) {
    const ch = body[i]
    if (ch !== '\\') { bytes.push(...new TextEncoder().encode(ch)); continue }
    const next = body[++i]
    if (/[0-7]/.test(next)) { bytes.push(parseInt(body.slice(i, i + 3), 8)); i += 2 }
    else bytes.push(({ n: 10, t: 9, '"': 34, '\\': 92 } as Record<string, number>)[next] ?? next.charCodeAt(0))
  }
  return new TextDecoder().decode(new Uint8Array(bytes))
}
const stripPrefix = (value: string) => unquote(value.trim()).replace(/^[ab]\//, '')
const HUNK = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@ ?(.*)$/

export function parseDiff(patch: string): DiffFile[] {
  const files: DiffFile[] = []
  let file: DiffFile | null = null
  let hunk: DiffHunk | null = null
  let oldNo = 0, newNo = 0
  const lines = patch.split('\n')
  if (lines[lines.length - 1] === '') lines.pop()
  for (const line of lines) {
    if (line.startsWith('diff --git ')) {
      const header = line.slice(11)
      const split = header.lastIndexOf(' b/')
      const quoted = header.match(/^"(?:[^"\\]|\\.)*" "(?:[^"\\]|\\.)*"$/)
      const path = quoted ? stripPrefix(header.slice(header.indexOf('" "') + 2)) : split >= 0 ? stripPrefix(header.slice(split + 1)) : stripPrefix(header)
      file = { path, oldPath: null, header: [line], hunks: [], binary: false, added: 0, removed: 0, isNew: false, isDeleted: false, modeOnly: false }
      files.push(file)
      hunk = null
      continue
    }
    if (!file) continue
    const m = HUNK.exec(line)
    if (m) {
      oldNo = +m[1]
      newNo = +m[3]
      hunk = { header: line, section: m[5] || '', oldStart: oldNo, newStart: newNo, lines: [] }
      file.hunks.push(hunk)
      continue
    }
    if (!hunk) {
      file.header.push(line)
      if (line.startsWith('+++ ') && !line.endsWith('/dev/null')) file.path = stripPrefix(line.slice(4))
      else if (line.startsWith('rename from ')) file.oldPath = unquote(line.slice(12))
      else if (line.startsWith('rename to ')) file.path = unquote(line.slice(10))
      else if (line.startsWith('new file mode')) file.isNew = true
      else if (line.startsWith('deleted file mode')) file.isDeleted = true
      else if (line.startsWith('Binary files ') || line.startsWith('GIT binary patch')) file.binary = true
      continue
    }
    const sign = line[0]
    if (sign === '+') { file.added++; hunk.lines.push({ type: 'add', text: line.slice(1), old: null, new: newNo++ }) }
    else if (sign === '-') { file.removed++; hunk.lines.push({ type: 'del', text: line.slice(1), old: oldNo++, new: null }) }
    else if (sign === ' ' || line === '') hunk.lines.push({ type: 'ctx', text: line.slice(1), old: oldNo++, new: newNo++ })
    else if (sign === '\\') { const last = hunk.lines[hunk.lines.length - 1]; if (last) last.noEol = true }
  }
  for (const f of files) f.modeOnly = !f.binary && !f.hunks.length && f.header.some((h) => h.startsWith('old mode'))
  return files
}

/**
 * Патч только с выбранными строками. Для прямого применения (подготовить строки из «неподготовленных»)
 * невыбранное добавление выбрасывается, а невыбранное удаление становится контекстом. Для обратного
 * (убрать из подготовленных, отменить в рабочей копии) — наоборот. Номера блоков пересчитывает git (--recount).
 */
export function partialPatch(file: DiffFile, selected: (hunk: number, line: number) => boolean, reverse: boolean): string | null {
  const out: string[] = []
  let partial = false
  file.hunks.forEach((hunk, h) => hunk.lines.forEach((l, i) => { if (l.type !== 'ctx' && !selected(h, i)) partial = true }))
  file.hunks.forEach((hunk, h) => {
    if (!hunk.lines.some((l, i) => l.type !== 'ctx' && selected(h, i))) return
    const body: string[] = []
    let oldCount = 0, newCount = 0
    hunk.lines.forEach((l, i) => {
      let sign: string | null
      if (l.type === 'ctx') sign = ' '
      else if (selected(h, i)) sign = l.type === 'add' ? '+' : '-'
      else if (l.type === 'add') sign = reverse ? ' ' : null
      else sign = reverse ? null : ' '
      if (sign === null) return
      body.push(sign + l.text)
      if (l.noEol) body.push('\\ No newline at end of file')
      if (sign !== '+') oldCount++
      if (sign !== '-') newCount++
    })
    const oldStart = oldCount && !hunk.oldStart ? 1 : hunk.oldStart
    const newStart = newCount && !hunk.newStart ? 1 : hunk.newStart
    out.push(`@@ -${oldStart},${oldCount} +${newStart},${newCount} @@`, ...body)
  })
  if (!out.length) return null
  // Часть нового или удалённого файла — уже обычное изменение: файл остаётся с обеих сторон.
  // eslint-disable-next-line no-control-regex -- git берёт путь в кавычки только из-за этих символов
  const quote = (p: string) => (/["\\\x00-\x1f]/.test(p) ? JSON.stringify(p) : p)
  const header = partial && (file.isNew || file.isDeleted)
    ? file.header.filter((l) => !/^(new|deleted) file mode /.test(l)).map((l) =>
      l === '--- /dev/null' ? `--- ${quote(`a/${file.path}`)}` : l === '+++ /dev/null' ? `+++ ${quote(`b/${file.path}`)}` : l)
    : file.header
  return [...header, ...out].join('\n') + '\n'
}

/** Патч целого блока. */
export function hunkPatch(file: DiffFile, index: number): string | null {
  return partialPatch(file, (h) => h === index, false)
}

/** Пары удалённых и добавленных строк подряд — для подсветки изменённых слов внутри строки. */
export function pairLines(lines: DiffLine[]): Map<number, number> {
  const pairs = new Map<number, number>()
  let i = 0
  while (i < lines.length) {
    if (lines[i].type !== 'del') { i++; continue }
    const delStart = i
    while (i < lines.length && lines[i].type === 'del') i++
    const addStart = i
    while (i < lines.length && lines[i].type === 'add') i++
    const dels = addStart - delStart, adds = i - addStart
    if (adds && dels === adds && dels <= 40) {
      for (let k = 0; k < dels; k++) { pairs.set(delStart + k, addStart + k); pairs.set(addStart + k, delStart + k) }
    }
  }
  return pairs
}

export type SplitRow = { left: { line: DiffLine; index: number } | null; right: { line: DiffLine; index: number } | null }

/** Строки блока для двух колонок: удаления слева, добавления справа, контекст — в обеих. */
export function splitRows(lines: DiffLine[]): SplitRow[] {
  const rows: SplitRow[] = []
  let i = 0
  while (i < lines.length) {
    const line = lines[i]
    if (line.type === 'ctx') { rows.push({ left: { line, index: i }, right: { line, index: i } }); i++; continue }
    const dels: number[] = [], adds: number[] = []
    while (i < lines.length && lines[i].type === 'del') dels.push(i++)
    while (i < lines.length && lines[i].type === 'add') adds.push(i++)
    for (let k = 0; k < Math.max(dels.length, adds.length); k++) {
      rows.push({
        left: k < dels.length ? { line: lines[dels[k]], index: dels[k] } : null,
        right: k < adds.length ? { line: lines[adds[k]], index: adds[k] } : null,
      })
    }
  }
  return rows
}

const LANGS: Record<string, string> = {
  ts: 'typescript', tsx: 'typescript', mts: 'typescript', cts: 'typescript', js: 'javascript', jsx: 'javascript', mjs: 'javascript', cjs: 'javascript',
  py: 'python', pyw: 'python', rb: 'ruby', go: 'go', rs: 'rust', java: 'java', kt: 'kotlin', kts: 'kotlin', swift: 'swift',
  c: 'c', h: 'c', cc: 'cpp', cpp: 'cpp', cxx: 'cpp', hpp: 'cpp', cs: 'csharp', php: 'php', css: 'css', scss: 'scss', less: 'less',
  html: 'xml', htm: 'xml', xml: 'xml', svg: 'xml', vue: 'xml', json: 'json', yml: 'yaml', yaml: 'yaml', toml: 'ini', ini: 'ini',
  md: 'markdown', sh: 'bash', bash: 'bash', zsh: 'bash', ps1: 'powershell', psm1: 'powershell', sql: 'sql', lua: 'lua', r: 'r',
  pl: 'perl', dockerfile: 'dockerfile', makefile: 'makefile', graphql: 'graphql', bat: 'dos', cmd: 'dos',
}

/** Язык подсветки по имени файла (как его называет highlight.js). */
export function languageOf(path: string): string | null {
  const name = path.split('/').pop()?.toLowerCase() || ''
  if (name === 'dockerfile' || name.startsWith('dockerfile.')) return 'dockerfile'
  if (name === 'makefile') return 'makefile'
  const ext = name.includes('.') ? name.split('.').pop()! : ''
  return LANGS[ext] ?? null
}
