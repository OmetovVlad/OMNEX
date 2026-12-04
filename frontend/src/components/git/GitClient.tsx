import {
  Archive, ArchiveRestore, ArrowDown, ArrowUp, Check, ChevronDown, CloudDownload, Copy, Eye, FolderGit2, GitBranch, GitBranchPlus,
  GitCommitHorizontal, GitMerge, History, ListOrdered, ScanText, GitCompare, FolderTree, Boxes, PanelLeft, Pencil, RefreshCw, RotateCcw, Search, Server, Tag, Trash2, TriangleAlert, Undo2, X,
} from '../../lib/icons'
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { api, ApiError } from '../../api'
import { baseName } from '../../lib/format'
import { insideRepo, OPERATION_NAMES, type GitActionResult, type GitBranches, type GitCommit, type GitCommitFile, type GitFile, type GitRepo, type GitStash, type GitStatus, type GitSubmodule, type GitTag, type GitWorktree } from '../../lib/git'
import { useGitClient } from '../../lib/git-client'
import type { RefBadge } from '../../lib/git-graph'
import { sessionFolder } from '../../lib/sessions'
import { closeWindow } from '../../lib/windows'
import { toast, useChatFolder, useStore } from '../../store'
import { Dropdown, MenuDivider, MenuItem, MenuLabel } from '../Dropdown'
import { Window } from '../Window'
import { BlameView } from './GitBlame'
import { ChangesView, withOrig } from './GitChanges'
import { CommitView } from './GitCommitView'
import { copyText } from './GitDiff'
import { CommitList } from './GitGraph'
import { GitSidebar } from './GitSidebar'
import { RebaseDialog, type RebaseStep } from './GitRebase'
import { ContextMenuHost, DialogHost, Splitter, spinner, useConfirm, useContextMenu, useDialog, useStored, type MenuEntry } from './GitUi'

type Local = GitBranches['local'][number]
type Remote = GitBranches['remote'][number]
type View = 'changes' | 'commits'
type SearchMode = 'message' | 'author' | 'hash' | 'content'

const REPO_KEY = 'git-client:repo'
const PAGE = 300
const query = (params: Record<string, string | number | boolean | null | undefined>) =>
  new URLSearchParams(Object.entries(params).filter(([, v]) => v !== null && v !== undefined && v !== false && v !== '').map(([k, v]) => [k, String(v)])).toString()
const SEARCH_MODES: { value: SearchMode; label: string }[] = [
  { value: 'message', label: 'Сообщение' }, { value: 'author', label: 'Автор' }, { value: 'hash', label: 'SHA' }, { value: 'content', label: 'Код (-S)' },
]

export default function GitClient() {
  const [title, setTitle] = useState<{ name: string; sub: string }>({ name: 'Git', sub: '' })
  return <Window id="git" title={title.name} subtitle={title.sub || undefined} icon={<FolderGit2 size={16} />}
    size={{ w: 1320, h: 840 }} min={{ w: 560, h: 380 }} onClose={() => closeWindow('git')}>
    <DialogHost><ContextMenuHost><ClientBody onTitle={setTitle} /></ContextMenuHost></DialogHost>
  </Window>
}

function ClientBody({ onTitle }: { onTitle: (t: { name: string; sub: string }) => void }) {
  const requested = useGitClient((s) => s.root)
  const nonce = useGitClient((s) => s.nonce)
  const chatFolder = useChatFolder()
  const [root, setRoot] = useState<string | null>(() => requested || chatFolder || localStorage.getItem(REPO_KEY))
  useEffect(() => { if (requested && nonce) setRoot(requested) }, [requested, nonce])

  const ask = useDialog()
  const confirmDialog = useConfirm()
  const openMenu = useContextMenu()

  const [status, setStatus] = useState<GitStatus | null>(null)
  const [loadError, setLoadError] = useState<{ root: string; text: string; missing: boolean } | null>(null)
  const [loading, setLoading] = useState(false)
  const [refs, setRefs] = useState<GitBranches | null>(null)
  const [view, setView] = useState<View>('commits')
  const [selected, setSelected] = useState<string | null>(null)
  const [selectedRef, setSelectedRef] = useState<string | null>(null)
  const [focusKey, setFocusKey] = useState(0)
  const [commits, setCommits] = useState<GitCommit[]>([])
  const [more, setMore] = useState(false)
  const [commitsLoading, setCommitsLoading] = useState(false)
  const [loadingMore, setLoadingMore] = useState(false)
  const [search, setSearch] = useState('')
  const [applied, setApplied] = useState('')
  const [mode, setMode] = useStored<SearchMode>('git-client:search-mode', 'message')
  const [fileFilter, setFileFilter] = useState<string | null>(null)
  const [compareWith, setCompareWith] = useState<string | null>(null)
  const [swapped, setSwapped] = useState(false)
  const [blame, setBlame] = useState<{ file: string; rev: string | null } | null>(null)
  const [rebaseFrom, setRebaseFrom] = useState<{ base: string | null; label: string } | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState('')
  const [revision, setRevision] = useState(0)
  const [graphRevision, setGraphRevision] = useState(0)
  const [repoMenu, setRepoMenu] = useState(false)
  const [repos, setRepos] = useState<GitRepo[] | null>(null)
  const [sidebarWidth, setSidebarWidth] = useStored('git-client:sidebar', 250)
  const [listHeight, setListHeight] = useStored('git-client:list-height', 330)
  const [sidebarOpen, setSidebarOpen] = useState(false)
  const [pullMode, setPullMode] = useStored<'ff-only' | 'merge' | 'rebase'>('git-client:pull-mode', 'ff-only')
  const [width, setWidth] = useState(1200)
  const busyRef = useRef(false)
  const pendingReveal = useRef<string | null>(null)
  const request = useRef(0)
  const box = useRef<HTMLDivElement>(null)
  const searchInput = useRef<HTMLInputElement>(null)
  const repoButton = useRef<HTMLButtonElement>(null)
  const compact = width < 980
  const tight = width < 720

  useEffect(() => {
    const el = box.current
    if (!el) return
    const ro = new ResizeObserver(() => setWidth(el.clientWidth))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  // ---------- загрузка ----------

  const loadStatus = useCallback(async (quiet = false) => {
    if (!root) return
    const id = ++request.current
    if (!quiet) setLoading(true)
    try {
      const next = await api<GitStatus>(`/api/git/status?${query({ path: root })}`)
      if (id !== request.current) return
      setStatus(next)
      setLoadError(null)
      localStorage.setItem(REPO_KEY, next.root)
    } catch (e: any) {
      if (id !== request.current || quiet) return
      setStatus(null)
      setLoadError({ root, text: e.message, missing: e instanceof ApiError && e.status === 404 })
    } finally {
      if (id === request.current) setLoading(false)
    }
  }, [root])

  useEffect(() => {
    setStatus(null); setRefs(null); setCommits([]); setSelected(null); setSelectedRef(null); setError(''); setFileFilter(null)
    setCompareWith(null); setBlame(null); setRebaseFrom(null)
    setSearch(''); setApplied('')
    void loadStatus()
  }, [loadStatus])

  // Агент может менять файлы в любой момент — статус обновляется сам, пока окно видно.
  useEffect(() => {
    if (!root) return
    const tick = () => { if (document.visibilityState === 'visible' && !busyRef.current) void loadStatus(true) }
    const timer = window.setInterval(tick, 4000)
    window.addEventListener('focus', tick)
    return () => { clearInterval(timer); window.removeEventListener('focus', tick) }
  }, [root, loadStatus])

  const repoRoot = status?.root ?? null
  useEffect(() => {
    if (!repoRoot) return
    const controller = new AbortController()
    api<GitBranches>(`/api/git/branches?${query({ path: repoRoot })}`, { signal: controller.signal })
      .then(setRefs).catch(() => {})
    return () => controller.abort()
  }, [repoRoot, revision, status?.oid, status?.branch, status?.ahead, status?.behind, status?.stashes.length])

  const refsKey = refs ? [...refs.local.map((b) => b.oid), ...refs.remote.map((b) => b.oid), ...(refs.tags || []).map((t) => t.oid)].join(',') : ''
  const graphMode = !applied && !fileFilter
  const logUrl = (skip: number) => `/api/git/log?${query({ path: repoRoot, all: true, limit: PAGE, skip, search: applied, mode: applied ? mode : null, file: fileFilter })}`
  useEffect(() => {
    if (!repoRoot) return
    const controller = new AbortController()
    setCommitsLoading(true)
    api<{ commits: GitCommit[]; more: boolean }>(logUrl(0), { signal: controller.signal })
      .then((d) => {
        setCommits(d.commits); setMore(d.more)
        const wanted = pendingReveal.current
        if (wanted && d.commits.some((c) => c.hash === wanted)) { pendingReveal.current = null; setSelected(wanted); setFocusKey((k) => k + 1) }
      })
      .catch((e) => { if (!controller.signal.aborted) { setCommits([]); setError(e.message) } })
      .finally(() => { if (!controller.signal.aborted) setCommitsLoading(false) })
    return () => controller.abort()
  }, [repoRoot, applied, mode, fileFilter, status?.oid, refsKey, graphRevision]) // eslint-disable-line react-hooks/exhaustive-deps

  // Подгрузка читает актуальный список из ref: reveal() вызывает её несколько раз подряд
  const list = useRef({ commits, more, loading: false })
  list.current.commits = commits
  list.current.more = more
  const loadMore = useCallback(async (): Promise<GitCommit[] | null> => {
    const state = list.current
    if (state.loading || !state.more || !repoRoot) return null
    state.loading = true
    setLoadingMore(true)
    try {
      const d = await api<{ commits: GitCommit[]; more: boolean }>(logUrl(state.commits.length))
      const next = [...state.commits, ...d.commits]
      state.commits = next
      state.more = d.more
      setCommits(next)
      setMore(d.more)
      return next
    } catch (e: any) { toast(e.message); return null } finally { state.loading = false; setLoadingMore(false) }
  }, [repoRoot, applied, mode, fileFilter]) // eslint-disable-line react-hooks/exhaustive-deps

  // Без выбора показываем коммит HEAD, как Fork
  useEffect(() => {
    if (view !== 'commits' || !commits.length) return
    if (selected && (selected.startsWith('stash@') || commits.some((c) => c.hash === selected))) return
    setSelected(commits.find((c) => c.hash === status?.oid)?.hash ?? commits[0].hash)
  }, [commits, view]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const t = window.setTimeout(() => setApplied(search.trim()), 350)
    return () => clearTimeout(t)
  }, [search])

  useEffect(() => {
    onTitle({
      name: status ? `Git · ${status.name}` : 'Git',
      sub: status ? [status.branch ?? `HEAD ${status.oid?.slice(0, 7) ?? ''}`, status.root].join(' · ') : '',
    })
  }, [status?.name, status?.branch, status?.oid, status?.root]) // eslint-disable-line react-hooks/exhaustive-deps

  const needRepos = repoMenu || !root || (!!loadError && !status)
  useEffect(() => {
    if (!needRepos) return
    const controller = new AbortController()
    const folders = useStore.getState().sessions.map((s) => sessionFolder(s))
    const paths = [...new Set([chatFolder, ...folders].filter((p): p is string => !!p))].slice(0, 80)
    api<GitRepo[]>('/api/git/repos', { method: 'POST', json: { paths }, signal: controller.signal })
      .then(setRepos).catch((e) => { if (!controller.signal.aborted) { setRepos([]); toast(e.message) } })
    return () => controller.abort()
  }, [needRepos, chatFolder])

  const agentBusy = useStore((s) => {
    if (!repoRoot) return false
    for (const sid of s.running) {
      const v = s.views[sid]
      const session = s.sessions.find((x) => x.id === sid)
      if (insideRepo(v?.cwd ?? session?.cwd, repoRoot)) return true
    }
    return false
  })

  // ---------- операции ----------

  const post = <T,>(url: string, body: object) => api<T>(url, { method: 'POST', json: { path: repoRoot, ...body } })
  const perform = async <T extends { status?: GitStatus }>(label: string, fn: () => Promise<T>): Promise<T | null> => {
    if (busyRef.current) return null
    busyRef.current = true
    setBusy(label)
    setError('')
    ++request.current
    try {
      const result = await fn()
      ++request.current
      if (result.status) setStatus(result.status)
      setRevision((v) => v + 1)
      return result
    } finally {
      busyRef.current = false
      setBusy(null)
    }
  }
  const fail = (e: any) => {
    setError(e?.message || String(e))
    void loadStatus(true)
    setRevision((v) => v + 1)
  }
  const agentOk = async (what: string) =>
    !agentBusy || confirmDialog('Агент работает в репозитории', `Агент сейчас работает в этом репозитории. ${what} изменит файлы у него «под руками».`, 'Продолжить')
  const run = async (action: string, args: Record<string, unknown> = {}, opts: { label?: string; agent?: string; done?: string | ((r: GitActionResult) => string) } = {}) => {
    if (opts.agent && !(await agentOk(opts.agent))) return null
    try {
      const r = await perform(opts.label ?? action, () => post<GitActionResult>('/api/git/action', { action, args }))
      if (!r) return null
      if (r.conflict) { toast('Конфликт: разрешите его в «Локальных изменениях»'); setView('changes'); if (r.output?.includes('stash')) setError(r.output) }
      else if (opts.done) toast(typeof opts.done === 'function' ? opts.done(r) : opts.done)
      return r
    } catch (e) { fail(e); return null }
  }

  const current = status?.branch ?? null
  const currentLabel = current ?? 'HEAD'

  const checkout = async (branch: string, extra: { track?: string } = {}) => {
    if (!(await agentOk('Переключение ветки'))) return
    const label = `checkout:${extra.track ?? branch}`
    const call = (stash: boolean) => perform(label, () => post<GitActionResult & { stashed: boolean }>('/api/git/checkout', { branch, ...extra, stash }))
    try {
      const r = await call(false)
      if (r) toast(`Ветка ${r.status.branch ?? branch}`)
    } catch (e: any) {
      if (/would be overwritten/.test(e.message) && await confirmDialog('Незакоммиченные изменения', `Изменения мешают переключиться на «${branch}». Спрятать их в stash и переключиться? Вернуть их можно из раздела Stash.`, 'Спрятать и переключиться')) {
        try { const r = await call(true); if (r) toast(`Изменения спрятаны в stash · ветка ${r.status.branch ?? branch}`) } catch (e2) { fail(e2) }
      } else fail(e)
    }
  }

  const newBranch = async (start?: { rev: string; label: string }) => {
    const v = await ask({
      title: start ? `Новая ветка от ${start.label}` : `Новая ветка от ${currentLabel}`, submit: 'Создать', icon: <GitBranchPlus size={16} />,
      fields: [{ kind: 'text', key: 'name', label: 'Имя ветки', placeholder: 'feature/…', required: true, mono: true }, { kind: 'checkbox', key: 'checkout', label: 'Сразу переключиться на неё', value: true }],
    })
    if (!v) return
    await run('branch.create', { name: String(v.name).trim(), start: start?.rev, checkout: v.checkout }, { agent: v.checkout ? 'Переключение ветки' : undefined, done: `Ветка ${String(v.name).trim()} создана` })
  }

  const mergeDialog = async (ref: string, label: string) => {
    const v = await ask({
      title: `Слить ${label} в ${currentLabel}`, submit: 'Слить', icon: <GitMerge size={16} />,
      fields: [{ kind: 'radio', key: 'mode', value: 'ff', options: [
        { value: 'ff', label: 'Обычное слияние', hint: 'перемотка, если возможно; иначе коммит слияния' },
        { value: 'no-ff', label: 'Всегда коммит слияния (--no-ff)', hint: 'история ветки видна отдельно' },
        { value: 'ff-only', label: 'Только перемотка (--ff-only)', hint: 'откажет, если ветки разошлись' },
        { value: 'squash', label: 'Сжать в один коммит (--squash)', hint: 'изменения подготовятся, коммит создадите сами' },
      ] }],
    })
    if (!v) return
    const r = await run('merge', { ref, mode: v.mode }, { label: 'merge', agent: 'Слияние' })
    if (r && !r.conflict) {
      if (v.mode === 'squash') { toast('Изменения подготовлены — закоммитьте их'); setView('changes') } else toast(`${label} слита в ${currentLabel}`)
    }
  }
  const rebase = async (onto: string, label: string) => {
    if (!(await confirmDialog(`Rebase ${currentLabel} на ${label}`, `Коммиты ветки «${currentLabel}», которых нет в «${label}», будут переписаны поверх неё. Если ветка уже отправлена, потом понадобится push с --force-with-lease.`, 'Rebase'))) return
    await run('rebase', { onto }, { agent: 'Rebase', done: `Ветка ${currentLabel} перенесена на ${label}` })
  }
  const reset = async (commit: string, label: string) => {
    const v = await ask({
      title: `Сбросить ${currentLabel} на ${label}`, submit: 'Сбросить', danger: true, icon: <RotateCcw size={16} />,
      fields: [{ kind: 'radio', key: 'mode', value: 'mixed', options: [
        { value: 'soft', label: 'Soft', hint: 'изменения коммитов останутся подготовленными' },
        { value: 'mixed', label: 'Mixed', hint: 'изменения останутся в рабочей копии, неподготовленными' },
        { value: 'hard', label: 'Hard — удалить изменения', hint: 'рабочая копия станет как в этом коммите; незакоммиченное пропадёт', danger: true },
      ] }],
    })
    if (!v) return
    await run('reset', { commit, mode: v.mode }, { agent: 'Сброс ветки', done: `${currentLabel} сброшена на ${label}` })
  }
  const createTag = async (commit: string, label: string) => {
    const v = await ask({
      title: `Новый тег на ${label}`, submit: 'Создать', icon: <Tag size={16} />,
      fields: [
        { kind: 'text', key: 'name', label: 'Имя тега', placeholder: 'v1.0.0', required: true, mono: true },
        { kind: 'textarea', key: 'message', label: 'Сообщение (тег станет аннотированным)', rows: 2 },
        { kind: 'checkbox', key: 'push', label: 'Отправить на сервер', value: false },
      ],
    })
    if (!v) return
    const name = String(v.name).trim()
    const r = await run('tag.create', { name, commit, message: v.message }, { done: `Тег ${name} создан` })
    if (r && v.push) await run('tag.push', { name }, { label: 'push', done: `Тег ${name} отправлен` })
  }
  const deleteBranch = async (b: Local) => {
    const v = await ask({
      title: `Удалить ветку ${b.name}`, submit: 'Удалить', danger: true, icon: <Trash2 size={16} />,
      fields: [
        { kind: 'note', text: b.ahead > 0 ? `В ветке есть неотправленные коммиты: ${b.ahead}.` : 'Локальная ветка будет удалена.', tone: b.ahead > 0 ? 'warn' : 'muted' },
        ...(b.upstream && !b.gone ? [{ kind: 'checkbox' as const, key: 'remote', label: `Удалить и на сервере (${b.upstream})`, value: false }] : []),
      ],
    })
    if (!v) return
    const drop = (force: boolean) => perform(`delete:${b.name}`, () => post<GitActionResult>('/api/git/branch/delete', { branch: b.name, force }))
    try {
      await drop(false)
    } catch (e: any) {
      if (!/not fully merged/.test(e.message)) { fail(e); return }
      if (!(await confirmDialog('Ветка не слита', `В ветке «${b.name}» есть коммиты, которых нет в текущей ветке. Удалить её принудительно? Коммиты останутся только в reflog.`, 'Удалить принудительно', true))) return
      try { await drop(true) } catch (e2) { fail(e2); return }
    }
    toast(`Ветка ${b.name} удалена`)
    if (v.remote && b.upstream) await run('branch.delete_remote', { ref: b.upstream }, { label: 'push', done: `Ветка ${b.upstream} удалена на сервере` })
  }
  const renameBranch = async (b: Local) => {
    const v = await ask({ title: `Переименовать ${b.name}`, submit: 'Переименовать', icon: <Pencil size={16} />, fields: [{ kind: 'text', key: 'name', label: 'Новое имя', value: b.name, required: true, mono: true }] })
    if (v && String(v.name).trim() !== b.name) await run('branch.rename', { branch: b.name, name: String(v.name).trim() }, { done: 'Ветка переименована' })
  }
  const setUpstream = async (b: Local) => {
    const options = [{ value: '', label: '— не связывать —' }, ...(refs?.remote || []).map((r) => ({ value: r.name, label: r.name }))]
    const guess = refs?.remote.find((r) => r.short === b.name)?.name ?? ''
    const v = await ask({ title: `Удалённая ветка для ${b.name}`, submit: 'Сохранить', icon: <Server size={16} />, fields: [{ kind: 'select', key: 'upstream', label: 'Связать с', value: b.upstream ?? guess, options }] })
    if (v) await run('branch.upstream', { branch: b.name, upstream: v.upstream || null }, { done: v.upstream ? `${b.name} → ${v.upstream}` : 'Связь снята' })
  }
  const pull = async (modeOverride?: 'ff-only' | 'merge' | 'rebase', autostash = false) => {
    await run('pull', { mode: modeOverride ?? pullMode, autostash }, { agent: 'Pull', done: (r) => (r.output?.includes('Already up to date') ? 'Уже актуально' : 'Ветка обновлена') })
  }
  const pullOptions = async () => {
    const v = await ask({
      title: `Pull в ${currentLabel}`, submit: 'Pull', icon: <ArrowDown size={16} />,
      fields: [
        { kind: 'radio', key: 'mode', value: pullMode, options: [
          { value: 'ff-only', label: 'Только перемотка (--ff-only)', hint: 'безопасно: откажет, если ветки разошлись' },
          { value: 'merge', label: 'Слияние (merge)', hint: 'при расхождении создаст коммит слияния' },
          { value: 'rebase', label: 'Rebase', hint: 'локальные коммиты встанут поверх полученных' },
        ] },
        { kind: 'checkbox', key: 'autostash', label: 'Спрятать изменения на время pull (--autostash)', value: false },
      ],
    })
    if (!v) return
    setPullMode(v.mode as typeof pullMode)
    await pull(v.mode as typeof pullMode, !!v.autostash)
  }
  const push = async (branch?: string, opts: { force?: boolean; tags?: boolean; remote?: string } = {}) => {
    const target = branch ?? current
    const b = refs?.local.find((x) => x.name === target)
    await run('push', { branch: branch ?? null, ...opts }, { label: 'push', done: b && !b.upstream ? `Ветка ${target} опубликована` : 'Коммиты отправлены' })
  }
  const pushOptions = async () => {
    const remotes = status?.remotes || []
    const b = refs?.local.find((x) => x.name === current)
    const v = await ask({
      title: `Push ${currentLabel}`, submit: 'Push', icon: <ArrowUp size={16} />,
      fields: [
        ...(remotes.length > 1 || !b?.upstream ? [{ kind: 'select' as const, key: 'remote', label: 'Remote', value: b?.upstream?.split('/')[0] ?? (remotes.includes('origin') ? 'origin' : remotes[0] ?? ''), options: remotes.map((r) => ({ value: r, label: r })) }] : []),
        { kind: 'checkbox', key: 'force', label: 'Принудительно (--force-with-lease)', hint: 'перезапишет ветку на сервере, если там нет чужих новых коммитов', value: false },
        { kind: 'checkbox', key: 'tags', label: 'Вместе с тегами (--follow-tags)', value: false },
      ],
    })
    if (!v) return
    const remote = v.remote && (!b?.upstream || !b.upstream.startsWith(`${v.remote}/`)) ? String(v.remote) : undefined
    await push(undefined, { force: !!v.force, tags: !!v.tags, remote })
  }
  const stashSave = async () => {
    const v = await ask({
      title: 'Спрятать изменения (stash)', submit: 'Спрятать', icon: <Archive size={16} />,
      fields: [
        { kind: 'text', key: 'message', label: 'Подпись', placeholder: 'например: черновик формы входа' },
        { kind: 'checkbox', key: 'untracked', label: 'Вместе с новыми файлами', value: true },
        { kind: 'checkbox', key: 'keep_index', label: 'Оставить подготовленное в рабочей копии (--keep-index)', value: false },
        { kind: 'checkbox', key: 'staged', label: 'Спрятать только подготовленное (--staged)', value: false },
      ],
    })
    if (v) await run('stash.save', v, { label: 'stash', agent: 'Stash', done: 'Изменения спрятаны в stash' })
  }
  const stashOp = async (action: 'pop' | 'apply' | 'drop', s: GitStash) => {
    if (action === 'drop' && !(await confirmDialog('Удалить stash', `Удалить «${s.subject}»? Спрятанные изменения пропадут.`, 'Удалить', true))) return
    if (action !== 'drop' && !(await agentOk('Возврат изменений из stash'))) return
    try {
      const r = await perform(`stash:${action}`, () => post<GitActionResult>('/api/git/stash', { action, index: s.index }))
      if (!r) return
      if (r.status.files.some((f) => f.conflict)) { toast('Конфликт при возврате из stash'); setView('changes') }
      else toast(action === 'drop' ? 'Stash удалён' : action === 'pop' ? 'Изменения возвращены, stash удалён' : 'Изменения применены')
      if (action !== 'apply' && selected?.startsWith('stash@')) setSelected(null)
      if (action !== 'drop') setView('changes')
    } catch (e) { fail(e) }
  }
  const addRemote = async () => {
    const v = await ask({ title: 'Добавить remote', submit: 'Добавить', icon: <Server size={16} />, fields: [
      { kind: 'text', key: 'name', label: 'Имя', value: status?.remotes.length ? '' : 'origin', required: true, mono: true },
      { kind: 'text', key: 'url', label: 'Адрес', placeholder: 'https://github.com/…/….git', required: true, mono: true },
    ] })
    if (v) {
      const r = await run('remote.add', { name: String(v.name).trim(), url: String(v.url).trim() }, { done: 'Remote добавлен' })
      if (r) await run('fetch', { remote: String(v.name).trim() }, { label: 'fetch' })
    }
  }
  const runRebase = async (todo: RebaseStep[], autostash: boolean) => {
    const r = await run('rebase.interactive', { base: rebaseFrom?.base ?? null, todo, autostash }, { label: 'rebase', agent: 'Rebase', done: (r) => r.output || 'Rebase выполнен' })
    if (r && !r.conflict) { setView('commits'); setSelected(null) }
    return !!r
  }
  const opStep = (step: 'continue' | 'skip' | 'abort') => {
    const names = { continue: 'Продолжено', skip: 'Шаг пропущен', abort: 'Операция отменена' }
    void run(`op.${step}`, {}, { label: `op:${step}`, done: (r) => (r.status.operation ? `${names[step]} · ещё не закончено` : names[step]) })
  }

  const stage = async (files: string[], add: boolean) => {
    try { await perform(add ? 'stage' : 'unstage', () => post<GitActionResult>('/api/git/stage', { files, stage: add })) } catch (e) { fail(e) }
  }
  const apply = async (patch: string, cached: boolean, reverse: boolean, label: string) => {
    if (!cached && !(await confirmDialog('Отменить изменения', 'Выбранные изменения в рабочей копии пропадут. Это нельзя отменить.', 'Отменить изменения', true))) return
    await run('apply', { patch, cached, reverse }, { label: 'apply', done: label })
  }
  const discard = async (files: GitFile[], stagedToo: boolean) => {
    const names = files.length === 1 ? `«${files[0].path}»` : `файлов: ${files.length}`
    const untracked = files.filter((f) => f.untracked).length
    if (!(await confirmDialog('Отменить изменения', `${stagedToo ? 'Все изменения (и подготовленные)' : 'Неподготовленные изменения'} ${names} пропадут.${untracked ? ` Новые файлы (${untracked}) будут удалены.` : ''} Это нельзя отменить.`, 'Отменить изменения', true))) return
    await run('discard', { files: stagedToo ? withOrig(files) : files.map((f) => f.path), staged: stagedToo }, { agent: 'Отмена изменений', done: 'Изменения отменены' })
  }
  const resolve = async (files: string[], side: 'ours' | 'theirs') => {
    await run('resolve', { files, side }, { done: side === 'ours' ? 'Взята наша версия' : 'Взята их версия' })
  }
  const commit = async (message: string, opts: { amend: boolean; all: boolean; push: boolean }) => {
    try {
      const r = await perform('commit', () => post<GitActionResult & { commit: string }>('/api/git/commit', { message, all: opts.all, amend: opts.amend }))
      if (!r) return false
      toast(`${opts.amend ? 'Коммит исправлен' : 'Коммит создан'}: ${r.commit}`)
      if (opts.push) await push(undefined, { force: opts.amend && !refs?.local.find((b) => b.current)?.ahead })
      return true
    } catch (e) { fail(e); return false }
  }

  // ---------- выбор ----------

  const byHash = useMemo(() => new Map(commits.map((c) => [c.hash, c])), [commits])
  const reveal = async (oid: string | undefined, refKey: string | null) => {
    setView('commits')
    setSelectedRef(refKey)
    setCompareWith(null)
    setBlame(null)
    if (!oid) return
    // Из поиска — сначала вернуть полный граф, коммит выберется после загрузки
    if (!graphMode) { pendingReveal.current = oid; setSearch(''); setApplied(''); setFileFilter(null); return }
    let loaded: GitCommit[] | null = list.current.commits
    for (let page = 0; loaded && !loaded.some((c) => c.hash === oid) && page < 15 && list.current.more; page++) loaded = await loadMore()
    const found = loaded?.find((c) => c.hash === oid)
    if (found) { setSelected(found.hash); setFocusKey((k) => k + 1) }
    else toast('Коммит не найден в загруженной истории')
  }
  const upstreams = useMemo(() => Object.fromEntries((refs?.local || []).map((b) => [b.name, b.upstream])), [refs])
  const remoteNames = status?.remotes ?? []

  // ---------- меню ----------

  const commitMenu = (c: GitCommit): MenuEntry[] => {
    const here = (refs?.local || []).filter((b) => b.oid === c.hash && !b.current)
    const label = c.short
    return [
      { title: `${c.short} · ${c.subject}` },
      ...here.map((b): MenuEntry => ({ label: `Переключиться на «${b.name}»`, icon: <GitBranch size={14} />, onClick: () => void checkout(b.name) })),
      { label: 'Переключиться на этот коммит (detached HEAD)', icon: <Eye size={14} />, onClick: () => void run('checkout.detach', { commit: c.hash }, { agent: 'Переключение', done: `HEAD на ${label}` }) },
      'divider',
      { label: 'Новая ветка отсюда…', icon: <GitBranchPlus size={14} />, onClick: () => void newBranch({ rev: c.hash, label }) },
      { label: 'Новый тег…', icon: <Tag size={14} />, onClick: () => void createTag(c.hash, label) },
      'divider',
      { label: `Cherry-pick в «${currentLabel}»`, icon: <GitCommitHorizontal size={14} />, disabled: c.hash === status?.oid, onClick: () => void run('cherry-pick', { commit: c.hash }, { agent: 'Cherry-pick', done: `Коммит ${label} перенесён` }) },
      { label: 'Revert — отменить коммит новым', icon: <Undo2 size={14} />, onClick: () => void run('revert', { commit: c.hash }, { agent: 'Revert', done: `Коммит ${label} отменён` }) },
      { label: `Слить в «${currentLabel}»…`, icon: <GitMerge size={14} />, disabled: !current || c.hash === status?.oid, onClick: () => void mergeDialog(c.hash, label) },
      { label: `Rebase «${currentLabel}» сюда`, icon: <GitBranch size={14} />, disabled: !current || c.hash === status?.oid, onClick: () => void rebase(c.hash, label) },
      { label: `Сбросить «${currentLabel}» сюда…`, icon: <RotateCcw size={14} />, danger: true, onClick: () => void reset(c.hash, label) },
      { label: 'Интерактивный rebase начиная с этого…', icon: <ListOrdered size={14} />, disabled: !!status?.operation,
        onClick: () => setRebaseFrom({ base: c.parents[0] ?? null, label: c.parents[0] ? c.parents[0].slice(0, 7) : 'самого начала' }) },
      ...(selected && selected !== c.hash && !selected.startsWith('stash@') ? [{ label: 'Сравнить с выбранным', icon: <GitCompare size={14} />, onClick: () => { setCompareWith(c.hash); setSwapped(false) } } as MenuEntry] : []),
      'divider',
      { label: 'Копировать', icon: <Copy size={14} />, children: [
        { label: 'SHA', onClick: () => copyText(c.hash, 'SHA скопирован') },
        { label: 'Короткий SHA', onClick: () => copyText(c.short, 'SHA скопирован') },
        { label: 'Сообщение', onClick: () => copyText(c.subject, 'Сообщение скопировано') },
      ] },
    ]
  }
  const localMenu = (b: Local): MenuEntry[] => [
    { title: b.name },
    ...(!b.current ? [{ label: 'Переключиться', icon: <Check size={14} />, onClick: () => void checkout(b.name) } as MenuEntry] : []),
    ...(!b.current && current ? [
      { label: `Слить «${b.name}» в «${current}»…`, icon: <GitMerge size={14} />, onClick: () => void mergeDialog(b.name, b.name) } as MenuEntry,
      { label: `Rebase «${current}» на «${b.name}»`, icon: <GitBranch size={14} />, onClick: () => void rebase(b.name, b.name) } as MenuEntry,
    ] : []),
    ...(!b.current && b.behind > 0 ? [{ label: `Перемотать до ${b.upstream}`, icon: <ArrowDown size={14} />, onClick: () => void run('branch.ff', { branch: b.name }, { done: `${b.name} обновлена` }) } as MenuEntry] : []),
    ...(b.current && b.upstream ? [{ label: 'Pull', icon: <ArrowDown size={14} />, onClick: () => void pull() } as MenuEntry] : []),
    ...(remoteNames.length ? [{ label: b.upstream ? `Push в ${b.upstream}` : 'Опубликовать на сервере', icon: <ArrowUp size={14} />, onClick: () => void push(b.name) } as MenuEntry] : []),
    'divider',
    { label: `Новая ветка от «${b.name}»…`, icon: <GitBranchPlus size={14} />, onClick: () => void newBranch({ rev: b.name, label: b.name }) },
    { label: 'Переименовать…', icon: <Pencil size={14} />, onClick: () => void renameBranch(b) },
    ...(remoteNames.length ? [{ label: 'Связать с удалённой веткой…', icon: <Server size={14} />, onClick: () => void setUpstream(b) } as MenuEntry] : []),
    { label: 'Новый тег…', icon: <Tag size={14} />, onClick: () => void createTag(b.oid || b.hash, b.name) },
    { label: 'Копировать имя', icon: <Copy size={14} />, onClick: () => copyText(b.name, 'Имя ветки скопировано') },
    ...(!b.current ? ['divider', { label: 'Удалить…', icon: <Trash2 size={14} />, danger: true, onClick: () => void deleteBranch(b) }] as MenuEntry[] : []),
  ]
  const remoteMenu = (b: Remote): MenuEntry[] => [
    { title: b.name },
    b.local
      ? { label: `Переключиться на «${b.local}»`, icon: <Check size={14} />, disabled: b.local === current, onClick: () => void checkout(b.local!) }
      : { label: `Создать «${b.short}» и переключиться`, icon: <CloudDownload size={14} />, onClick: () => void checkout(b.short, { track: b.name }) },
    ...(current ? [
      { label: `Слить в «${current}»…`, icon: <GitMerge size={14} />, onClick: () => void mergeDialog(b.name, b.name) } as MenuEntry,
      { label: `Rebase «${current}» на «${b.name}»`, icon: <GitBranch size={14} />, onClick: () => void rebase(b.name, b.name) } as MenuEntry,
    ] : []),
    { label: 'Новая ветка отсюда…', icon: <GitBranchPlus size={14} />, onClick: () => void newBranch({ rev: b.name, label: b.name }) },
    { label: 'Копировать имя', icon: <Copy size={14} />, onClick: () => copyText(b.name, 'Имя ветки скопировано') },
    'divider',
    { label: 'Удалить на сервере…', icon: <Trash2 size={14} />, danger: true, onClick: async () => {
      if (await confirmDialog(`Удалить ${b.name}`, `Ветка «${b.short}» будет удалена в удалённом репозитории ${b.remote} для всех.`, 'Удалить на сервере', true))
        await run('branch.delete_remote', { ref: b.name }, { label: 'push', done: `Ветка ${b.name} удалена` })
    } },
  ]
  const tagMenu = (t: GitTag): MenuEntry[] => [
    { title: t.name },
    { label: 'Показать коммит', icon: <Eye size={14} />, onClick: () => void reveal(t.oid, `T:${t.name}`) },
    { label: 'Переключиться на тег (detached)', icon: <Check size={14} />, onClick: () => void run('checkout.detach', { commit: t.name }, { agent: 'Переключение', done: `HEAD на ${t.name}` }) },
    { label: 'Новая ветка от тега…', icon: <GitBranchPlus size={14} />, onClick: () => void newBranch({ rev: t.name, label: t.name }) },
    ...(remoteNames.length ? [{ label: 'Отправить на сервер', icon: <ArrowUp size={14} />, onClick: () => void run('tag.push', { name: t.name }, { label: 'push', done: `Тег ${t.name} отправлен` }) } as MenuEntry] : []),
    { label: 'Копировать имя', icon: <Copy size={14} />, onClick: () => copyText(t.name, 'Имя тега скопировано') },
    'divider',
    { label: 'Удалить тег', icon: <Trash2 size={14} />, danger: true, onClick: async () => {
      if (await confirmDialog(`Удалить тег ${t.name}`, 'Локальный тег будет удалён. На сервере он останется.', 'Удалить', true)) await run('tag.delete', { name: t.name }, { done: 'Тег удалён' })
    } },
    ...(remoteNames.length ? [{ label: 'Удалить на сервере…', icon: <Trash2 size={14} />, danger: true, onClick: async () => {
      if (await confirmDialog(`Удалить тег ${t.name} на сервере`, 'Тег будет удалён в удалённом репозитории для всех.', 'Удалить', true)) await run('tag.delete_remote', { name: t.name }, { label: 'push', done: 'Тег удалён на сервере' })
    } } as MenuEntry] : []),
  ]
  const stashMenu = (s: GitStash): MenuEntry[] => [
    { title: s.subject },
    { label: 'Показать изменения', icon: <Eye size={14} />, onClick: () => { setView('commits'); setSelected(`stash@{${s.index}}`); setSelectedRef(`S:${s.index}`) } },
    { label: 'Применить (apply)', icon: <ArchiveRestore size={14} />, onClick: () => void stashOp('apply', s) },
    { label: 'Применить и удалить (pop)', icon: <Undo2 size={14} />, onClick: () => void stashOp('pop', s) },
    'divider',
    { label: 'Удалить', icon: <Trash2 size={14} />, danger: true, onClick: () => void stashOp('drop', s) },
  ]
  const remoteGroupMenu = (name: string, url: string): MenuEntry[] => [
    { title: url || name },
    { label: `Fetch ${name}`, icon: <CloudDownload size={14} />, onClick: () => void run('fetch', { remote: name }, { label: 'fetch', done: `Получено с ${name}` }) },
    ...(url ? [{ label: 'Копировать адрес', icon: <Copy size={14} />, onClick: () => copyText(url, 'Адрес скопирован') } as MenuEntry] : []),
    'divider',
    { label: 'Удалить remote…', icon: <Trash2 size={14} />, danger: true, onClick: async () => {
      if (await confirmDialog(`Удалить remote ${name}`, 'Связь с удалённым репозиторием и его ветки будут удалены локально. На сервере ничего не изменится.', 'Удалить', true))
        await run('remote.remove', { name }, { done: 'Remote удалён' })
    } },
  ]
  const openRepo = (path: string) => { setRoot(path); setView('commits') }
  const addWorktree = async () => {
    const v = await ask({
      title: 'Новая рабочая копия (worktree)', submit: 'Создать', icon: <FolderTree size={16} />,
      fields: [
        { kind: 'note', text: 'Отдельная папка с другой веткой того же репозитория — можно работать в двух ветках сразу, не переключаясь. Папка появится рядом с текущей.' },
        { kind: 'text', key: 'branch', label: 'Ветка', placeholder: 'feature/…', required: true, mono: true },
        { kind: 'checkbox', key: 'create', label: `Создать новую ветку от ${currentLabel}`, value: true },
        { kind: 'text', key: 'name', label: 'Имя папки', value: `${status?.name ?? 'repo'}-worktree`, required: true },
        { kind: 'checkbox', key: 'open', label: 'Открыть её в клиенте', value: false },
      ],
    })
    if (!v) return
    const r = await run('worktree.add', { name: String(v.name).trim(), branch: String(v.branch).trim(), create: v.create }, { label: 'worktree', done: 'Рабочая копия создана' }) as (GitActionResult & { path?: string }) | null
    if (r?.path && v.open) openRepo(r.path)
  }
  const worktreeMenu = (w: GitWorktree): MenuEntry[] => [
    { title: w.path },
    { label: 'Открыть в клиенте', icon: <FolderTree size={14} />, disabled: w.current || !w.allowed, onClick: () => openRepo(w.path) },
    { label: 'Копировать путь', icon: <Copy size={14} />, onClick: () => copyText(w.path, 'Путь скопирован') },
    ...(!w.current ? ['divider', { label: 'Удалить рабочую копию…', icon: <Trash2 size={14} />, danger: true, onClick: async () => {
      const v = await ask({ title: 'Удалить рабочую копию', submit: 'Удалить', danger: true, icon: <Trash2 size={16} />, fields: [
        { kind: 'note', text: `Папка ${w.path} будет удалена. Ветка ${w.branch ?? ''} останется в репозитории.` },
        { kind: 'checkbox', key: 'force', label: 'Даже если там есть незакоммиченные изменения (--force)', value: false },
      ] })
      if (v) await run('worktree.remove', { path: w.path, force: v.force }, { label: 'worktree', done: 'Рабочая копия удалена' })
    } }] as MenuEntry[] : []),
  ]
  const submoduleMenu = (m: GitSubmodule): MenuEntry[] => [
    { title: m.path },
    { label: 'Открыть в клиенте', icon: <Boxes size={14} />, disabled: !m.allowed || m.state === 'missing', onClick: () => openRepo(m.abs) },
    { label: m.state === 'missing' ? 'Загрузить (update --init)' : 'Обновить до записанного коммита', icon: <RefreshCw size={14} />, onClick: () => void run('submodule.update', { path: m.path }, { label: 'fetch', agent: 'Обновление подмодуля', done: `Подмодуль ${m.path} обновлён` }) },
    { label: 'Копировать путь', icon: <Copy size={14} />, onClick: () => copyText(m.path, 'Путь скопирован') },
  ]
  const refMenu = (e: React.MouseEvent, badge: RefBadge) => {
    if (badge.kind === 'local') { const b = refs?.local.find((x) => x.name === badge.name); if (b) openMenu(e, localMenu(b)) }
    else if (badge.kind === 'remote') { const b = refs?.remote.find((x) => x.name === badge.name); if (b) openMenu(e, remoteMenu(b)) }
    else if (badge.kind === 'tag') { const t = refs?.tags?.find((x) => x.name === badge.name); if (t) openMenu(e, tagMenu(t)) }
  }
  const refOpen = (badge: RefBadge) => {
    if (badge.kind === 'local' && !badge.current) void checkout(badge.name)
    else if (badge.kind === 'remote') { const b = refs?.remote.find((x) => x.name === badge.name); if (b) void (b.local ? checkout(b.local) : checkout(b.short, { track: b.name })) }
  }
  const ignoreEntries = (path: string): MenuEntry[] => {
    const name = path.replace(/\/$/, '').split('/').pop() || path
    const ext = !path.endsWith('/') && name.includes('.') ? name.slice(name.lastIndexOf('.')) : null
    const dir = path.includes('/') ? path.slice(0, path.replace(/\/$/, '').lastIndexOf('/') + 1) : null
    return [
      { label: `Этот путь: /${path}`, onClick: () => void run('ignore', { pattern: `/${path}` }, { done: 'Добавлено в .gitignore' }) },
      ...(ext ? [{ label: `Все *${ext}`, onClick: () => void run('ignore', { pattern: `*${ext}` }, { done: 'Добавлено в .gitignore' }) } as MenuEntry] : []),
      ...(dir ? [{ label: `Папку /${dir}`, onClick: () => void run('ignore', { pattern: `/${dir}` }, { done: 'Добавлено в .gitignore' }) } as MenuEntry] : []),
    ]
  }
  const changeFileMenu = (files: GitFile[], area: 'unstaged' | 'staged'): MenuEntry[] => {
    const one = files.length === 1 ? files[0] : null
    const conflicts = files.filter((f) => f.conflict)
    return [
      { title: one ? one.path : `Файлов: ${files.length}` },
      area === 'unstaged'
        ? { label: conflicts.length === files.length ? 'Отметить решённым' : 'Подготовить', icon: <ArrowDown size={14} className="rotate-180" />, onClick: () => void stage(withOrig(files), true) }
        : { label: 'Убрать из подготовленных', icon: <ArrowDown size={14} />, onClick: () => void stage(withOrig(files), false) },
      ...(conflicts.length ? [
        { label: 'Взять нашу версию', onClick: () => void resolve(conflicts.map((f) => f.path), 'ours') } as MenuEntry,
        { label: 'Взять их версию', onClick: () => void resolve(conflicts.map((f) => f.path), 'theirs') } as MenuEntry,
      ] : []),
      ...(files.some((f) => !f.conflict) ? [{ label: area === 'staged' ? 'Отменить все изменения…' : 'Отменить изменения…', icon: <Undo2 size={14} />, danger: true, onClick: () => void discard(files.filter((f) => !f.conflict), area === 'staged') } as MenuEntry] : []),
      'divider',
      ...(one?.untracked ? [{ label: 'Добавить в .gitignore', icon: <X size={14} />, children: ignoreEntries(one.path) } as MenuEntry] : []),
      ...(one && !one.untracked ? [{ label: 'История файла', icon: <History size={14} />, onClick: () => { setFileFilter(one.path); setView('commits') } } as MenuEntry] : []),
      ...(one && !one.untracked && !(area === 'staged' ? one.x === 'D' : one.y === 'D') ? [{ label: 'Blame — кто менял строки', icon: <ScanText size={14} />, onClick: () => setBlame({ file: one.path, rev: null }) } as MenuEntry] : []),
      ...(one ? [{ label: 'Копировать путь', icon: <Copy size={14} />, onClick: () => copyText(one.path, 'Путь скопирован') } as MenuEntry] : []),
    ]
  }
  const commitFileMenu = (f: GitCommitFile, commit: string): MenuEntry[] => [
    { title: f.path },
    { label: 'История файла', icon: <History size={14} />, onClick: () => { setFileFilter(f.path); setView('commits') } },
    ...(f.status !== 'D' && !f.untracked ? [{ label: 'Blame в этой версии', icon: <ScanText size={14} />, onClick: () => setBlame({ file: f.path, rev: commit }) } as MenuEntry] : []),
    { label: 'Копировать путь', icon: <Copy size={14} />, onClick: () => copyText(f.path, 'Путь скопирован') },
  ]

  // ---------- горячие клавиши ----------

  const onKeyDown = (e: React.KeyboardEvent) => {
    const typing = (e.target as HTMLElement).closest('input, textarea, select')
    if ((e.ctrlKey || e.metaKey) && (e.key === 'f' || e.key === 'а') && view === 'commits') { e.preventDefault(); searchInput.current?.focus(); searchInput.current?.select() }
    else if (e.key === 'F5' || ((e.ctrlKey || e.metaKey) && (e.key === 'r' || e.key === 'к'))) { e.preventDefault(); void loadStatus(); setRevision((v) => v + 1); setGraphRevision((v) => v + 1) }
    else if (!typing && (e.ctrlKey || e.metaKey) && e.key === '1') { e.preventDefault(); setView('changes') }
    else if (!typing && (e.ctrlKey || e.metaKey) && e.key === '2') { e.preventDefault(); setView('commits'); setSelectedRef(null) }
  }

  // ---------- разметка ----------

  const repoChoices = repos === null
    ? <div className="flex items-center gap-2 px-3 py-3 text-xs text-faint">{spinner()} Поиск репозиториев…</div>
    : repos.length === 0 ? <div className="px-3 py-3 text-xs text-faint">В папках проектов репозиториев не найдено</div>
    : null
  const choose = (path: string) => { setRoot(path); setRepoMenu(false); setView('commits') }

  if (!status) {
    return <div ref={box} className="min-h-0 flex-1 overflow-y-auto p-5" onKeyDown={onKeyDown}>
      {loading ? <div className="flex items-center justify-center gap-2 py-20 text-sm text-faint">{spinner(18)} Чтение репозитория…</div> : <div className="mx-auto max-w-xl">
        <div className="mb-1 flex items-center gap-2"><FolderGit2 size={20} className="text-accent" /><h2 className="text-base font-semibold">Git-клиент</h2></div>
        <p className={`mb-5 text-xs leading-relaxed whitespace-pre-wrap ${loadError && !loadError.missing ? 'text-bad' : 'text-faint'}`}>
          {!root ? 'Выберите репозиторий:' : loadError?.missing ? `Папка «${baseName(root)}» не находится в git-репозитории. Выберите другой:` : loadError?.text || 'Выберите репозиторий:'}
        </p>
        <div className="grid gap-2">
          {repoChoices ?? repos!.map((r) => <button key={r.root} onClick={() => choose(r.root)} title={r.root} className="flex w-full min-w-0 items-center gap-3 rounded-lg border border-line/70 px-3 py-2.5 text-left hover:bg-surface2">
            <FolderGit2 size={20} strokeWidth={1.5} className="shrink-0 text-accent" />
            <span className="min-w-0 flex-1"><span className="block truncate text-sm">{r.name}</span><span className="block truncate text-[11px] text-faint">{r.root}</span></span>
            {r.branch && <span className="flex max-w-40 shrink-0 items-center gap-1 text-[11px] text-muted"><GitBranch size={12} /><span className="truncate">{r.branch}</span></span>}
          </button>)}
        </div>
      </div>}
    </div>
  }

  const localCurrent = refs?.local.find((b) => b.current)
  const conflicts = status.files.filter((f) => f.conflict).length
  const toolButton = (props: { label: string; icon: ReactNode; onClick: () => void; disabled?: boolean; title: string; badge?: number; busyKey?: string; menu?: () => void }) =>
    <span className="flex shrink-0">
      <button onClick={props.onClick} disabled={props.disabled || !!busy} title={props.title}
        className={`git-tool ${props.menu ? 'rounded-r-none pr-1.5' : ''}`}>
        {busy && props.busyKey && busy === props.busyKey ? spinner(15) : props.icon}
        {!tight && <span>{props.label}</span>}
        {!!props.badge && <span className="git-tool-badge">{props.badge}</span>}
      </button>
      {props.menu && <button onClick={props.menu} disabled={props.disabled || !!busy} title={`${props.label}: параметры`} aria-label={`${props.label}: параметры`} className="git-tool rounded-l-none border-l-0 px-1"><ChevronDown size={12} /></button>}
    </span>

  const toolbar = <div className="flex shrink-0 items-center gap-1 overflow-x-auto border-b border-line px-2 py-1.5">
    {compact && <button onClick={() => setSidebarOpen(!sidebarOpen)} aria-pressed={sidebarOpen} title="Ветки и теги" className="git-tool"><PanelLeft size={15} /></button>}
    <button ref={repoButton} onClick={() => setRepoMenu(!repoMenu)} title={status.root} className="git-tool max-w-56 font-medium">
      <FolderGit2 size={15} className="text-accent" /><span className="truncate">{status.name}</span><ChevronDown size={12} className="text-faint" />
    </button>
    <span className="mx-1 h-5 w-px shrink-0 bg-line" />
    {toolButton({ label: 'Fetch', icon: <CloudDownload size={15} />, onClick: () => void run('fetch', {}, { label: 'fetch', done: (r) => (r.status.behind ? `На сервере новых коммитов: ${r.status.behind}` : 'Получено с сервера') }), disabled: !status.remotes.length, title: 'Fetch: получить с сервера новые коммиты, ветки и теги', busyKey: 'fetch' })}
    {toolButton({ label: 'Pull', icon: <ArrowDown size={15} />, onClick: () => void pull(), menu: () => void pullOptions(), disabled: !status.upstream, title: `Pull (${pullMode === 'ff-only' ? 'только перемотка' : pullMode})`, badge: status.behind, busyKey: 'pull' })}
    {toolButton({ label: status.upstream || !status.branch ? 'Push' : 'Publish', icon: <ArrowUp size={15} />, onClick: () => void push(), menu: () => void pushOptions(), disabled: !status.branch || !status.remotes.length, title: status.upstream ? 'Push: отправить коммиты' : 'Опубликовать ветку на сервере', badge: status.ahead, busyKey: 'push' })}
    <span className="mx-1 h-5 w-px shrink-0 bg-line" />
    {toolButton({ label: 'Stash', icon: <Archive size={15} />, onClick: () => void stashSave(), disabled: !status.files.length, title: 'Спрятать изменения в stash', busyKey: 'stash' })}
    {toolButton({ label: 'Pop', icon: <ArchiveRestore size={15} />, onClick: () => status.stashes[0] && void stashOp('pop', status.stashes[0]), disabled: !status.stashes.length, title: status.stashes[0] ? `Вернуть последний stash: ${status.stashes[0].subject}` : 'Stash пуст', busyKey: 'stash:pop' })}
    <span className="mx-1 h-5 w-px shrink-0 bg-line" />
    {toolButton({ label: 'Ветка', icon: <GitBranchPlus size={15} />, onClick: () => void newBranch(), title: 'Новая ветка', disabled: !status.oid })}
    {toolButton({ label: 'Merge', icon: <GitMerge size={15} />, disabled: !current || !refs, title: 'Слить другую ветку в текущую', busyKey: 'merge', onClick: async () => {
      const options = [...(refs?.local || []).filter((b) => !b.current).map((b) => ({ value: b.name, label: b.name })), ...(refs?.remote || []).map((b) => ({ value: b.name, label: b.name }))]
      if (!options.length) { toast('Нет других веток'); return }
      const v = await ask({ title: `Слить в ${currentLabel}`, submit: 'Дальше', icon: <GitMerge size={16} />, fields: [{ kind: 'select', key: 'ref', label: 'Ветка', value: options[0].value, options }] })
      if (v) await mergeDialog(String(v.ref), String(v.ref))
    } })}
    <span className="min-w-2 flex-1" />
    {view === 'commits' && <div className="flex h-7 min-w-36 shrink items-center rounded-md border border-line bg-bg focus-within:border-accent/60" style={{ width: tight ? 160 : 280 }}>
      <select value={mode} onChange={(e) => setMode(e.target.value as SearchMode)} title="Где искать" aria-label="Где искать" className="h-full shrink-0 rounded-l-md border-r border-line bg-transparent px-1 text-[11px] text-muted outline-none">
        {SEARCH_MODES.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
      </select>
      <Search size={12} className="ml-1.5 shrink-0 text-faint" />
      <input ref={searchInput} value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Поиск коммитов (Ctrl+F)" aria-label="Поиск коммитов"
        onKeyDown={(e) => { if (e.key === 'Escape' && search) { e.preventDefault(); e.stopPropagation(); setSearch('') } }}
        className="min-w-0 flex-1 bg-transparent px-1.5 text-[12px] outline-none placeholder:text-faint" />
      {search && <button onClick={() => setSearch('')} aria-label="Очистить поиск" className="px-1.5 text-faint hover:text-fg"><X size={12} /></button>}
    </div>}
    <button title="Обновить (F5)" aria-label="Обновить" onClick={() => { void loadStatus(); setRevision((v) => v + 1); setGraphRevision((v) => v + 1) }} className="git-tool"><RefreshCw size={15} className={loading ? 'animate-spin' : ''} /></button>
  </div>

  const banners = <>
    {status.operation && <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-line bg-warn/10 px-3 py-1.5 text-xs text-warn">
      <TriangleAlert size={14} className="shrink-0" />
      <span className="min-w-0 flex-1">{OPERATION_NAMES[status.operation]}{conflicts ? ` · конфликтов: ${conflicts}. Разрешите их и нажмите «Продолжить».` : ' · конфликты решены, можно продолжать.'}</span>
      {conflicts > 0 && view !== 'changes' && <button onClick={() => setView('changes')} className="git-hunk-btn">К конфликтам</button>}
      <button disabled={!!busy || conflicts > 0} onClick={() => opStep('continue')} className="git-hunk-btn">{busy === 'op:continue' ? spinner(12) : <Check size={12} />} Продолжить</button>
      {status.operation !== 'merge' && <button disabled={!!busy} onClick={() => opStep('skip')} className="git-hunk-btn">Пропустить</button>}
      <button disabled={!!busy} onClick={async () => { if (await confirmDialog('Отменить операцию', `${OPERATION_NAMES[status.operation!]} будет отменён(а), репозиторий вернётся в исходное состояние.`, 'Отменить', true)) opStep('abort') }} className="git-hunk-btn is-danger">Отменить</button>
    </div>}
    {agentBusy && <div className="flex shrink-0 items-center gap-2 border-b border-line bg-accent/10 px-3 py-1 text-[11px] text-accent">{spinner(12)} Агент сейчас работает в этом репозитории</div>}
    {error && <div role="alert" className="flex shrink-0 items-start gap-2 border-b border-line bg-bad/10 px-3 py-2 text-xs text-bad">
      <TriangleAlert size={14} className="mt-0.5 shrink-0" />
      <pre className="max-h-40 min-w-0 flex-1 overflow-auto font-sans whitespace-pre-wrap break-words">{error}</pre>
      <button title="Скрыть" aria-label="Скрыть ошибку" onClick={() => setError('')} className="shrink-0 rounded-sm p-0.5 hover:bg-bad/20"><X size={14} /></button>
    </div>}
  </>

  const sidebar = <GitSidebar status={status} refs={refs} view={view} selectedRef={selectedRef} busy={busy}
    onChanges={() => { setView('changes'); setSelectedRef(null); if (compact) setSidebarOpen(false) }}
    onCommits={() => { setView('commits'); setSelectedRef(null); setFileFilter(null); setSearch(''); if (compact) setSidebarOpen(false) }}
    onLocal={(b, open) => { if (open) { if (!b.current) void checkout(b.name) } else { void reveal(b.oid, `L:${b.name}`); if (compact) setSidebarOpen(false) } }}
    onRemote={(b, open) => { if (open) void (b.local ? checkout(b.local) : checkout(b.short, { track: b.name })); else { void reveal(b.oid, `R:${b.name}`); if (compact) setSidebarOpen(false) } }}
    onTag={(t) => { void reveal(t.oid, `T:${t.name}`); if (compact) setSidebarOpen(false) }}
    onStash={(s) => { setView('commits'); setSelected(`stash@{${s.index}}`); setSelectedRef(`S:${s.index}`); if (compact) setSidebarOpen(false) }}
    menus={{
      local: (e, b) => openMenu(e, localMenu(b)), remote: (e, b) => openMenu(e, remoteMenu(b)),
      remoteGroup: (e, name, url) => openMenu(e, remoteGroupMenu(name, url)), tag: (e, t) => openMenu(e, tagMenu(t)), stash: (e, s) => openMenu(e, stashMenu(s)),
      worktree: (e, w) => openMenu(e, worktreeMenu(w)), submodule: (e, m) => openMenu(e, submoduleMenu(m)),
    }}
    onOpenRepo={openRepo} onAddWorktree={() => void addWorktree()}
    onUpdateSubmodules={() => void run('submodule.update', {}, { label: 'fetch', agent: 'Обновление подмодулей', done: 'Подмодули обновлены' })}
    onNewBranch={() => void newBranch()} onAddRemote={() => void addRemote()} />

  const selectedCommit = selected && !selected.startsWith('stash@') ? byHash.get(selected) : null
  const detailActions = selectedCommit && <>
    <button disabled={!!busy || selectedCommit.hash === status.oid} onClick={() => void run('cherry-pick', { commit: selectedCommit.hash }, { agent: 'Cherry-pick', done: `Коммит ${selectedCommit.short} перенесён` })} className="git-small-btn" title={`Cherry-pick в ${currentLabel}`}><GitCommitHorizontal size={12} /> Cherry-pick</button>
    <button disabled={!!busy} onClick={() => void newBranch({ rev: selectedCommit.hash, label: selectedCommit.short })} className="git-small-btn"><GitBranchPlus size={12} /> Ветка</button>
    <button disabled={!!busy} onClick={() => void createTag(selectedCommit.hash, selectedCommit.short)} className="git-small-btn"><Tag size={12} /> Тег</button>
    <button onClick={(e) => openMenu(e, commitMenu(selectedCommit))} className="git-small-btn">Ещё…</button>
  </>
  const stashSelected = selected?.startsWith('stash@') ? status.stashes.find((s) => `stash@{${s.index}}` === selected) : null
  const stashActions = stashSelected && <>
    <button disabled={!!busy} onClick={() => void stashOp('apply', stashSelected)} className="git-small-btn"><ArchiveRestore size={12} /> Применить</button>
    <button disabled={!!busy} onClick={() => void stashOp('pop', stashSelected)} className="git-small-btn"><Undo2 size={12} /> Применить и удалить</button>
    <button disabled={!!busy} onClick={() => void stashOp('drop', stashSelected)} className="git-small-btn is-danger"><Trash2 size={12} /> Удалить</button>
  </>

  const filterChip = (fileFilter || applied) && <div className="flex shrink-0 items-center gap-2 border-b border-line bg-surface2/50 px-3 py-1 text-[11.5px]">
    {fileFilter ? <><History size={12} className="text-faint" /><span className="min-w-0 truncate">История файла <span className="font-mono">{fileFilter}</span></span></>
      : <><Search size={12} className="text-faint" /><span className="min-w-0 truncate">Найдено: {commits.length}{more ? '+' : ''} · {SEARCH_MODES.find((m) => m.value === mode)?.label.toLowerCase()} «{applied}»</span></>}
    <button onClick={() => { setFileFilter(null); setSearch(''); setApplied('') }} className="ml-auto flex shrink-0 items-center gap-1 text-muted hover:text-fg"><X size={12} /> Сбросить</button>
  </div>

  // Сравнение: «было» — более старый из двух коммитов (ниже в списке), если не поменяли местами
  const pair = (() => {
    if (!compareWith || !selected || selected.startsWith('stash@')) return null
    const a = commits.findIndex((c) => c.hash === selected), b = commits.findIndex((c) => c.hash === compareWith)
    const [older, newer] = a > b ? [selected, compareWith] : [compareWith, selected]
    return swapped ? { base: newer, commit: older } : { base: older, commit: newer }
  })()

  const commitsView = <div className="flex h-full min-h-0 flex-col">
    {filterChip}
    <div className="min-h-0 shrink-0" style={{ height: selected ? listHeight : undefined, flex: selected ? undefined : 1 }}>
      <CommitList commits={commits} graph={graphMode} selected={selected} head={status.oid} changes={status.total} changesSelected={false}
        more={more} loading={commitsLoading} loadingMore={loadingMore} remotes={remoteNames} upstreams={upstreams} compact={compact} focusKey={focusKey}
        empty={applied || fileFilter ? 'Ничего не найдено' : 'Коммитов пока нет'}
        compare={compareWith} onCompare={(h) => { setCompareWith(h); setSwapped(false) }}
        onSelect={(h) => { setSelected(h); setSelectedRef(null); setCompareWith(null) }} onSelectChanges={() => setView('changes')}
        onMenu={(e, c) => openMenu(e, commitMenu(c))} onRefMenu={refMenu} onRefOpen={refOpen}
        onOpen={(c) => { const b = refs?.local.find((x) => x.oid === c.hash && !x.current); if (b) void checkout(b.name) }}
        onMore={() => void loadMore()} />
    </div>
    {selected && <>
      <Splitter vertical value={listHeight} min={120} max={2000} onChange={setListHeight} />
      <div className="min-h-0 flex-1">
        <CommitView key={`${pair ? pair.base : ''}:${pair ? pair.commit : selected}`} root={status.root} commit={pair ? pair.commit : selected} base={pair?.base}
          onSwap={() => setSwapped(!swapped)} onCloseCompare={() => setCompareWith(null)} known={byHash} remotes={remoteNames} upstreams={upstreams} compact={compact}
          onSelectCommit={(h) => void reveal(h, null)} onRefMenu={refMenu} onRefOpen={refOpen}
          fileMenu={(f, c) => commitFileMenu(f, c)} actions={stashActions || detailActions} />
      </div>
    </>}
  </div>

  return <div ref={box} className="git-client relative flex min-h-0 flex-1 flex-col" onKeyDown={onKeyDown}>
    {toolbar}
    {repoMenu && <Dropdown anchor={repoButton} onClose={() => setRepoMenu(false)} width={360} title="Репозиторий">
      {chatFolder && <><MenuLabel>Папка этого чата</MenuLabel>
        <MenuItem icon={<FolderGit2 size={15} className="text-accent" />} label={baseName(chatFolder)} hint={chatFolder} onClick={() => choose(chatFolder)} /><MenuDivider /></>}
      <MenuLabel>Репозитории</MenuLabel>
      {repoChoices ?? repos!.map((r) => <MenuItem key={r.root} icon={<FolderGit2 size={15} className="text-faint" />} label={r.name} hint={[r.branch, r.root].filter(Boolean).join(' · ')} selected={insideRepo(status.root, r.root) && insideRepo(r.root, status.root)} onClick={() => choose(r.root)} />)}
    </Dropdown>}
    {banners}
    {rebaseFrom && <RebaseDialog root={status.root} base={rebaseFrom.base} baseLabel={rebaseFrom.label} dirty={status.files.length > 0}
      onClose={() => setRebaseFrom(null)} onRun={runRebase} />}
    <div className="relative flex min-h-0 flex-1">
      {!compact && <><div className="git-sidebar min-h-0 shrink-0" style={{ width: sidebarWidth }}>{sidebar}</div>
        <Splitter value={sidebarWidth} min={180} max={480} onChange={setSidebarWidth} /></>}
      {compact && sidebarOpen && <>
        <div className="absolute inset-0 z-[6] bg-black/30" onClick={() => setSidebarOpen(false)} />
        <div className="git-sidebar absolute inset-y-0 left-0 z-[7] w-72 max-w-[85%] border-r border-line shadow-xl">{sidebar}</div>
      </>}
      <div className="min-h-0 min-w-0 flex-1">
        {blame
          ? <BlameView key={`${blame.file}@${blame.rev}`} root={status.root} file={blame.file} rev={blame.rev} compact={compact}
            onClose={() => setBlame(null)} onSelectCommit={(h) => { setBlame(null); void reveal(h, null) }} />
          : view === 'changes'
          ? <ChangesView status={status} busy={busy} revision={revision} compact={compact}
            onStage={stage} onApply={apply} onDiscard={discard} onResolve={resolve} onCommit={commit} fileMenu={changeFileMenu} />
          : commitsView}
      </div>
    </div>
    <div className="git-statusbar flex h-6 shrink-0 items-center gap-3 border-t border-line px-3 text-[11px] text-faint">
      <span className="flex min-w-0 items-center gap-1"><GitBranch size={11} /><span className="truncate">{status.branch ?? `HEAD ${status.oid?.slice(0, 7) ?? ''} (detached)`}</span></span>
      {status.upstream && <span className="truncate">→ {status.upstream}</span>}
      {(status.ahead > 0 || status.behind > 0) && <span className="font-mono">↑{status.ahead} ↓{status.behind}</span>}
      {localCurrent?.gone && <span className="text-warn">удалённая ветка удалена</span>}
      <span className="flex-1" />
      {busy && <span className="flex items-center gap-1 text-muted">{spinner(11)} {busy.split(':')[0]}…</span>}
      <span>{status.total ? `Изменений: ${status.total}` : 'Чисто'}</span>
      <span className="hidden sm:inline">Ctrl+1 изменения · Ctrl+2 коммиты · F5</span>
    </div>
  </div>
}
