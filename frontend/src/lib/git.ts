import { foldPath } from './format'

export type GitFile = {
  path: string; orig: string | null; x: string; y: string
  staged: boolean; unstaged: boolean; untracked: boolean; conflict: boolean
}
export type GitStash = { index: number; date: number; subject: string }
export type GitStatus = {
  root: string; name: string; oid: string | null; branch: string | null; upstream: string | null
  ahead: number; behind: number; files: GitFile[]; truncated: boolean; total: number
  operation: 'merge' | 'rebase' | 'cherry-pick' | 'revert' | null; stashes: GitStash[]; remotes: string[]
}
export type GitBranch = {
  name: string; hash: string; date: number; subject: string; current: boolean
  upstream: string | null; ahead: number; behind: number; gone: boolean
}
export type GitRemoteBranch = {
  name: string; remote: string; short: string; hash: string; date: number; subject: string
  local: string | null; tracked: boolean
}
export type GitTag = { name: string; oid: string; date: number; subject: string; annotated: boolean }
export type GitRemote = { name: string; url: string }
export type GitBranches = {
  current: string | null; local: (GitBranch & { oid?: string })[]; remote: (GitRemoteBranch & { oid?: string })[]
  tags?: GitTag[]; remotes?: GitRemote[]; worktrees?: GitWorktree[]; submodules?: GitSubmodule[]
}
export type GitWorktree = { path: string; branch: string | null; head: string | null; detached: boolean; locked: boolean; current: boolean; allowed: boolean; bare: boolean }
export type GitSubmodule = { path: string; abs: string; head: string; state: 'ok' | 'missing' | 'changed' | 'conflict'; allowed: boolean }
export type GitCommit = {
  hash: string; short: string; author: string; email: string; date: number
  parents: string[]; refs: string[]; subject: string; unpushed?: boolean; committer?: string; cdate?: number
}
export type GitCommitFile = {
  path: string; orig: string | null; status: string; added: number; removed: number; binary: boolean; untracked?: boolean
}
export type GitCommitInfo = {
  hash: string; author: string; email: string; date: number; committer: string; committer_email: string; cdate: number
  parents: string[]; refs: string[]; message: string; files: GitCommitFile[]; total: number; branches: string[]
}
export type GitActionResult = { status: GitStatus; output?: string; conflict?: boolean }
export type GitCommitDetail = Omit<GitCommit, 'short' | 'subject' | 'unpushed'> & { message: string; patch: string; truncated: boolean }
export type GitRepo = { root: string; name: string; branch: string | null }
export type GitResult = { status: GitStatus }

export type PatchLine = { type: 'add' | 'del' | 'ctx' | 'hunk' | 'note'; text: string }
export type PatchFile = { path: string; oldPath: string | null; added: number; removed: number; binary: boolean; lines: PatchLine[] }

const unquote = (value: string) => value.startsWith('"') && value.endsWith('"') ? value.slice(1, -1).replace(/\\(.)/g, '$1') : value
const strip = (value: string) => unquote(value.trim()).replace(/^[ab]\//, '')

/** Unified diff из git → файлы с отдельными строками. */
export function parsePatch(patch: string): PatchFile[] {
  const files: PatchFile[] = []
  let file: PatchFile | null = null
  let inHunk = false
  for (const line of patch.split('\n')) {
    if (line.startsWith('diff --git ') || line.startsWith('diff --cc ')) {
      const header = line.replace(/^diff --(git|cc) /, '')
      const split = header.lastIndexOf(' b/')
      const path = split >= 0 ? strip(header.slice(split + 1)) : strip(header)
      file = { path, oldPath: null, added: 0, removed: 0, binary: false, lines: [] }
      files.push(file)
      inHunk = false
      continue
    }
    if (!file) continue
    if (line.startsWith('@@')) { inHunk = true; file.lines.push({ type: 'hunk', text: line }); continue }
    if (!inHunk) {
      if (line.startsWith('+++ ') && !line.endsWith('/dev/null')) file.path = strip(line.slice(4))
      else if (line.startsWith('rename from ')) file.oldPath = line.slice(12)
      else if (line.startsWith('rename to ')) file.path = line.slice(10)
      else if (line.startsWith('Binary files ') || line.startsWith('GIT binary patch')) file.binary = true
      continue
    }
    if (line.startsWith('+')) { file.added++; file.lines.push({ type: 'add', text: line.slice(1) }) }
    else if (line.startsWith('-')) { file.removed++; file.lines.push({ type: 'del', text: line.slice(1) }) }
    else if (line.startsWith('\\')) file.lines.push({ type: 'note', text: line.slice(2) })
    else if (line.startsWith(' ')) file.lines.push({ type: 'ctx', text: line.slice(1) })
  }
  return files
}

const CODE_NAMES: Record<string, string> = {
  M: 'изменён', A: 'добавлен', D: 'удалён', R: 'переименован', C: 'скопирован', T: 'сменил тип', U: 'конфликт',
}

/** Буква и подпись состояния файла в группе «подготовлено» или «изменения». */
export function fileState(file: GitFile, staged: boolean): { code: string; label: string; tone: string } {
  if (file.conflict) return { code: '!', label: 'конфликт', tone: 'text-bad' }
  if (file.untracked) return { code: 'U', label: 'новый, не отслеживается', tone: 'text-ok' }
  const code = staged ? file.x : file.y
  const tone = code === 'A' ? 'text-ok' : code === 'D' ? 'text-bad' : code === 'R' || code === 'C' ? 'text-info' : 'text-warn'
  return { code, label: CODE_NAMES[code] || code, tone }
}

export function splitPath(path: string) {
  const clean = path.replace(/\/$/, '')
  const i = clean.lastIndexOf('/')
  return { name: (i >= 0 ? clean.slice(i + 1) : clean) + (path.endsWith('/') ? '/' : ''), dir: i >= 0 ? clean.slice(0, i) : '' }
}

/** Папка внутри репозитория (без учёта регистра и вида слэшей — пути Windows). */
export function insideRepo(path: string | null | undefined, root: string) {
  if (!path) return false
  const norm = (value: string) => foldPath(value.replace(/\\/g, '/').replace(/\/+$/, ''))
  const p = norm(path)
  const r = norm(root)
  return p === r || p.startsWith(r + '/')
}

export type BranchNode<T> =
  | { kind: 'folder'; name: string; path: string; children: BranchNode<T>[]; count: number }
  | { kind: 'leaf'; name: string; item: T }

const collator = new Intl.Collator('ru', { numeric: true, sensitivity: 'base' })

/**
 * Ветки вида feature/x → дерево папок. Ветки верхнего уровня идут первыми в исходном порядке,
 * папки — следом по алфавиту. Цепочка папок без своих веток склеивается: «feature/auth».
 */
export function branchTree<T>(items: T[], pathOf: (item: T) => string, prefix = ''): BranchNode<T>[] {
  const leaves: BranchNode<T>[] = []
  const groups = new Map<string, T[]>()
  for (const item of items) {
    const rest = pathOf(item).slice(prefix.length)
    const slash = rest.indexOf('/')
    if (slash <= 0 || slash === rest.length - 1) { leaves.push({ kind: 'leaf', name: rest, item }); continue }
    const key = rest.slice(0, slash)
    const group = groups.get(key)
    if (group) group.push(item)
    else groups.set(key, [item])
  }
  const folders = [...groups].sort(([a], [b]) => collator.compare(a, b)).map(([name, group]): BranchNode<T> => {
    let label = name
    let path = `${prefix}${name}/`
    let children = branchTree(group, pathOf, path)
    while (children.length === 1 && children[0].kind === 'folder') {
      label += `/${children[0].name}`
      path = children[0].path
      children = children[0].children
    }
    return { kind: 'folder', name: label, path, children, count: group.length }
  })
  return [...leaves, ...folders]
}

/** Все папки дерева — например, чтобы свернуть их разом. */
export function treeFolders<T>(nodes: BranchNode<T>[]): string[] {
  return nodes.flatMap((n) => (n.kind === 'folder' ? [n.path, ...treeFolders(n.children)] : []))
}

export const OPERATION_NAMES: Record<string, string> = {
  merge: 'Идёт слияние (merge)', rebase: 'Идёт rebase', 'cherry-pick': 'Идёт cherry-pick', revert: 'Идёт revert',
}
