import { Archive, ArrowDown, ArrowUp, Check, ChevronDown, ChevronRight, CircleCheck, CloudDownload, Copy, Folder, FolderGit2, FolderOpen, AppWindow, GitBranch, GitBranchPlus, GitCommitHorizontal, Loader2, Minus, Plus, RefreshCw, Search, Trash2, TriangleAlert, Undo2, X } from '../lib/icons'
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { api, ApiError } from '../api'
import { baseName, timeAgo } from '../lib/format'
import { readSaved } from '../lib/explorer'
import { branchTree, fileState, insideRepo, OPERATION_NAMES, parsePatch, splitPath, treeFolders, type BranchNode, type GitBranch as LocalBranch, type GitBranches, type GitRemoteBranch, type GitCommit, type GitCommitDetail, type GitFile, type GitRepo, type GitResult, type GitStatus, type PatchFile } from '../lib/git'
import { sessionFolder } from '../lib/sessions'
import { openGitClient } from '../lib/git-client'
import { toast, useChatFolder, useStore } from '../store'
import { Dropdown, MenuDivider, MenuItem, MenuLabel } from './Dropdown'

type Tab = 'changes' | 'branches' | 'history'
type Diff = { patch: string; truncated: boolean; directory: boolean }

const REPO_KEY = 'git:repo'
const LINE_LIMIT = 400
const iconButton = 'shrink-0 rounded-md p-2 text-muted hover:bg-surface2 hover:text-fg'
const toolButton = 'flex shrink-0 items-center gap-1 rounded-md border border-line px-2 py-1.5 text-xs text-fg hover:bg-surface2'
const query = (params: Record<string, string | number | boolean | null | undefined>) =>
  new URLSearchParams(Object.entries(params).filter(([, v]) => v !== null && v !== undefined).map(([k, v]) => [k, String(v)])).toString()
const ago = (seconds: number) => timeAgo(seconds * 1000)
const samePath = (a: string, b: string) => insideRepo(a, b) && insideRepo(b, a)
const spinner = (size = 14) => <Loader2 size={size} className="shrink-0 animate-spin" />
const withOrig = (files: GitFile[]) => files.flatMap((f) => (f.orig ? [f.path, f.orig] : [f.path]))

export function GitPanel({ onClose }: { onClose: () => void }) {
  const current = useStore((s) => (s.page === 'chat' ? s.current : null))
  const chatFolder = useChatFolder()
  // Выбранный вручную репозиторий действует, пока открыт тот же чат; потом панель снова следует за чатом.
  const [picked, setPicked] = useState<{ chat: string | null; path: string } | null>(null)
  const target = picked && picked.chat === current ? picked.path : chatFolder || (current ? null : localStorage.getItem(REPO_KEY))
  // Последний репозиторий без открытого чата — только подсказка: если его больше нет, молча показываем список.
  const fromSaved = !current && !(picked && picked.chat === current)

  // Статус и ошибки показываются, только если относятся к текущей цели: после смены чата
  // прежний репозиторий сразу пропадает, и кнопку не нажать «не в том проекте».
  const [loaded, setLoaded] = useState<GitStatus | null>(null)
  const status = loaded && target && insideRepo(target, loaded.root) ? loaded : null
  const [failure, setFailure] = useState<{ target: string; text: string; missing: boolean } | null>(null)
  const loadError = failure && failure.target === target ? failure : null
  const [loading, setLoading] = useState(false)
  const [revision, setRevision] = useState(0)
  const [busy, setBusy] = useState<string | null>(null)
  const [opFailure, setOpFailure] = useState<{ root: string; text: string } | null>(null)
  const [tab, setTab] = useState<Tab>('changes')
  const [repoMenu, setRepoMenu] = useState(false)
  const [repos, setRepos] = useState<GitRepo[] | null>(null)
  const [messages, setMessages] = useState<Record<string, string>>({})
  const request = useRef(0)
  const busyRef = useRef(false)
  const repoButton = useRef<HTMLButtonElement>(null)
  const root = status?.root ?? null
  const opError = opFailure && opFailure.root === root ? opFailure.text : ''
  const setOpError = (text: string) => setOpFailure(text && root ? { root, text } : null)
  const setStatus = setLoaded

  const refresh = useCallback(async (quiet = false) => {
    const id = ++request.current
    if (!target) { setLoading(false); return }
    if (!quiet) setLoading(true)
    try {
      const next = await api<GitStatus>(`/api/git/status?${query({ path: target })}`)
      if (id !== request.current) return
      setLoaded(next)
      setFailure(null)
      localStorage.setItem(REPO_KEY, next.root)
    } catch (e: any) {
      if (id !== request.current || quiet) return
      setLoaded(null)
      if (fromSaved) localStorage.removeItem(REPO_KEY)
      setFailure({ target, text: fromSaved ? '' : e.message, missing: fromSaved || (e instanceof ApiError && e.status === 404) })
    } finally {
      if (id === request.current) setLoading(false)
    }
  }, [target, fromSaved])

  useEffect(() => { void refresh() }, [refresh])

  // Агент может менять файлы в любой момент — пока панель открыта, статус обновляется сам.
  useEffect(() => {
    if (!target) return
    const tick = () => { if (document.visibilityState === 'visible' && !busyRef.current) void refresh(true) }
    const timer = window.setInterval(tick, 5000)
    window.addEventListener('focus', tick)
    return () => { clearInterval(timer); window.removeEventListener('focus', tick) }
  }, [target, refresh])

  // Список чатов меняется часто, поэтому репозитории перечитываются только при открытии выбора.
  const needRepos = repoMenu || !target || !!loadError
  useEffect(() => {
    if (!needRepos) return
    const controller = new AbortController()
    const folders = useStore.getState().sessions.map((s) => sessionFolder(s))
    const paths = [...new Set([chatFolder, ...folders].filter((p): p is string => !!p))].slice(0, 80)
    api<GitRepo[]>('/api/git/repos', { method: 'POST', json: { paths }, signal: controller.signal })
      .then(setRepos)
      .catch((e) => { if (!controller.signal.aborted) { setRepos([]); toast(e.message) } })
    return () => controller.abort()
  }, [needRepos, chatFolder])

  const agentBusy = useStore((s) => {
    if (!root) return false
    for (const sid of s.running) {
      const view = s.views[sid]
      const session = s.sessions.find((x) => x.id === sid)
      if (insideRepo(view?.cwd ?? session?.cwd, root)) return true
    }
    return false
  })

  const choose = (path: string | null) => {
    setPicked(path ? { chat: current, path } : null)
    setRepoMenu(false)
    setTab('changes')
  }

  /** Операция над репозиторием: одна за раз, свежий статус приходит в ответе. */
  const perform = async <T extends Partial<GitResult>>(label: string, fn: () => Promise<T>): Promise<T | null> => {
    if (busyRef.current) return null
    busyRef.current = true
    setBusy(label)
    setOpError('')
    ++request.current // ответ опроса, начатого до операции, уже устарел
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
    setOpError(e?.message || String(e))
    void refresh(true)
    setRevision((v) => v + 1)
  }
  const act = async <T extends Partial<GitResult>>(label: string, fn: () => Promise<T>, done?: (result: T) => void) => {
    try {
      const result = await perform(label, fn)
      if (result) done?.(result)
    } catch (e) { fail(e) }
  }
  const post = <T,>(url: string, body: object) => api<T>(url, { method: 'POST', json: { path: root, ...body } })
  const agentWarning = (what: string) =>
    !agentBusy || confirm(`Агент сейчас работает в этом репозитории. ${what} изменит файлы у него «под руками». Продолжить?`)

  const checkout = async (branch: string, extra: { track?: string; create?: boolean } = {}) => {
    if (!status || !agentWarning('Переключение ветки')) return
    const label = `checkout:${extra.track ?? branch}`
    const done = (r: GitResult & { stashed?: boolean }) =>
      toast(`${r.stashed ? 'Изменения спрятаны в stash · ' : ''}${extra.create ? 'Создана ветка' : 'Ветка'} ${r.status.branch ?? branch}`)
    try {
      const result = await perform(label, () => post<GitResult & { stashed: boolean }>('/api/git/checkout', { branch, ...extra }))
      if (result) done(result)
    } catch (e: any) {
      if (/would be overwritten/.test(e.message) && confirm(`Незакоммиченные изменения мешают переключиться на «${branch}».\n\nСпрятать их в stash и переключиться? Вернуть их можно на вкладке «Изменения».`)) {
        await act(label, () => post<GitResult & { stashed: boolean }>('/api/git/checkout', { branch, ...extra, stash: true }), done)
      } else fail(e)
    }
  }

  const deleteBranch = async (name: string) => {
    if (!confirm(`Удалить локальную ветку «${name}»?`)) return
    try {
      const result = await perform(`delete:${name}`, () => post<GitResult>('/api/git/branch/delete', { branch: name }))
      if (result) toast(`Ветка ${name} удалена`)
    } catch (e: any) {
      if (/not fully merged/.test(e.message) && confirm(`В ветке «${name}» есть коммиты, которых нет в текущей ветке.\n\nУдалить её принудительно? Эти коммиты останутся только в reflog.`)) {
        await act(`delete:${name}`, () => post<GitResult>('/api/git/branch/delete', { branch: name, force: true }), () => toast(`Ветка ${name} удалена`))
      } else fail(e)
    }
  }

  const sync = (op: 'fetch' | 'pull' | 'push') => {
    if (op === 'pull' && !agentWarning('Pull')) return
    const publish = op === 'push' && !status?.upstream
    void act(op, () => post<GitResult & { output: string }>('/api/git/sync', { op }), (r) => toast(
      op === 'fetch' ? (r.status.behind ? `На сервере новых коммитов: ${r.status.behind}` : 'Сведения с сервера получены')
        : op === 'pull' ? 'Ветка обновлена' : publish ? `Ветка опубликована: ${r.status.upstream ?? ''}` : 'Коммиты отправлены'))
  }

  const stage = (files: string[], add: boolean) => act(add ? 'stage' : 'unstage', () => post<GitResult>('/api/git/stage', { files, stage: add }))

  const stash = (action: 'push' | 'pop' | 'drop', index = 0) => {
    if (action === 'drop' && !confirm('Удалить этот stash? Спрятанные в нём изменения пропадут.')) return
    if (action !== 'drop' && !agentWarning(action === 'push' ? 'Stash' : 'Возврат изменений из stash')) return
    void act(`stash:${action}:${index}`, () => post<GitResult>('/api/git/stash', { action, index }),
      () => toast(action === 'push' ? 'Изменения спрятаны в stash' : action === 'pop' ? 'Изменения возвращены из stash' : 'Stash удалён'))
  }

  const message = root ? messages[root] ?? '' : ''
  const setMessage = (text: string) => root && setMessages((m) => ({ ...m, [root]: text }))
  const commit = (all: boolean) => {
    if (!message.trim()) return
    void act('commit', () => post<GitResult & { commit: string }>('/api/git/commit', { message, all }), (r) => {
      setMessage('')
      toast(`Коммит ${r.commit} создан`)
    })
  }

  const repoChoices = (compact: boolean) => repos === null
    ? <div className="flex items-center gap-2 px-4 py-3 text-xs text-faint md:px-3">{spinner()} Поиск репозиториев…</div>
    : repos.length === 0 ? <div className="px-4 py-3 text-xs text-faint md:px-3">В папках проектов репозиториев не найдено</div>
    : repos.map((r) => compact
      ? <MenuItem key={r.root} icon={<FolderGit2 size={15} className="text-faint" />} label={r.name} hint={[r.branch, r.root].filter(Boolean).join(' · ')} selected={!!status && samePath(status.root, r.root)} onClick={() => choose(r.root)} />
      : <button key={r.root} onClick={() => choose(r.root)} title={r.root} className="flex w-full min-w-0 items-center gap-3 rounded-lg border border-line/60 px-3 py-2.5 text-left hover:bg-surface">
        <FolderGit2 size={20} strokeWidth={1.5} className="shrink-0 text-accent" />
        <span className="min-w-0 flex-1"><span className="block truncate text-sm">{r.name}</span><span className="block truncate text-[11px] text-faint">{r.root}</span></span>
        {r.branch && <span className="flex max-w-32 shrink-0 items-center gap-1 text-[11px] text-muted"><GitBranch size={12} /><span className="truncate">{r.branch}</span></span>}
      </button>)

  return (
    <section aria-label="Git" className="git-panel flex h-full min-h-0 min-w-0 flex-col">
      <header className="pt-safe flex min-h-12 shrink-0 items-center gap-1.5 border-b border-line px-2">
        <FolderGit2 size={17} className="ml-1 shrink-0 text-accent" />
        <button ref={repoButton} onClick={() => setRepoMenu(!repoMenu)} aria-haspopup="menu" aria-expanded={repoMenu} title={status?.root || 'Выбрать репозиторий'}
          className="flex min-w-0 items-center gap-1 rounded-md px-1.5 py-1 text-left text-sm font-medium hover:bg-surface2">
          <span className="truncate">{status?.name || 'Git'}</span>
          <ChevronDown size={14} className="shrink-0 text-faint" />
        </button>
        {status && picked && picked.chat === current && chatFolder && !insideRepo(chatFolder, status.root) && <span className="truncate text-[11px] text-faint">не папка чата</span>}
        <span className="flex-1" />
        <button title="Открыть полноценный Git-клиент: граф веток, построчная подготовка, merge, rebase, теги" aria-label="Открыть Git-клиент в окне"
          onClick={() => openGitClient(status?.root ?? target)} className={`${iconButton} flex items-center gap-1.5 text-xs`}>
          <AppWindow size={15} /><span className="hidden sm:inline">Клиент</span>
        </button>
        <button title="Обновить" aria-label="Обновить" disabled={!target} onClick={() => { void refresh(); setRevision((v) => v + 1) }} className={iconButton}>
          <RefreshCw size={15} className={loading ? 'animate-spin' : ''} />
        </button>
        <button title="Закрыть панель" aria-label="Закрыть панель" onClick={onClose} className={iconButton}><X size={19} /></button>
      </header>
      {repoMenu && <Dropdown anchor={repoButton} onClose={() => setRepoMenu(false)} width={340} title="Репозиторий">
        {chatFolder && <>
          <MenuLabel>Папка этого чата</MenuLabel>
          <MenuItem icon={<FolderGit2 size={15} className="text-accent" />} label={baseName(chatFolder)} hint={chatFolder} selected={!(picked && picked.chat === current)} onClick={() => choose(null)} />
          <MenuDivider />
        </>}
        <MenuLabel>Репозитории</MenuLabel>
        {repoChoices(true)}
      </Dropdown>}

      {!status ? <div className="min-h-0 flex-1 overflow-y-auto p-4">
        {loading ? <div className="flex items-center justify-center gap-2 py-16 text-sm text-faint">{spinner(18)} Чтение репозитория…</div> : <>
          <div className="mb-1 flex items-center gap-2"><FolderGit2 size={20} className="text-muted" /><h2 className="text-base font-medium">Git</h2></div>
          <p className={`mb-5 text-xs leading-relaxed whitespace-pre-wrap ${loadError && !loadError.missing ? 'text-bad' : 'text-faint'}`}>
            {!target || fromSaved ? (chatFolder === null && current ? 'У этого чата нет папки проекта. Выберите репозиторий:' : 'Выберите репозиторий:')
              : loadError?.missing ? `Папка «${baseName(target)}» не находится в git-репозитории. Выберите другой:` : loadError?.text}
          </p>
          <div className="grid gap-2">{repoChoices(false)}</div>
        </>}
      </div> : <>
        <div className="flex shrink-0 flex-wrap items-center gap-1.5 border-b border-line px-2 py-1.5 text-xs">
          <button onClick={() => setTab('branches')} title="Ветки: переключить или создать" className="flex min-w-0 max-w-full items-center gap-1.5 rounded-md border border-line bg-surface px-2 py-1.5 hover:border-faint">
            <GitBranch size={14} className="shrink-0 text-accent" />
            <span className="truncate font-medium">{status.branch ?? `HEAD ${status.oid?.slice(0, 7) ?? ''}`}</span>
            <ChevronDown size={13} className="shrink-0 text-faint" />
          </button>
          {status.upstream ? <span className="min-w-0 truncate text-faint" title="Связанная удалённая ветка">→ {status.upstream}</span>
            : status.branch ? <span className="text-faint">{status.remotes.length ? 'не опубликована' : 'без remote'}</span>
            : <span className="text-warn">HEAD отсоединён</span>}
          <div className="ml-auto flex items-center gap-1">
            <button title="Fetch: получить с сервера сведения о новых коммитах и ветках" aria-label="Fetch" disabled={!!busy || !status.remotes.length} onClick={() => sync('fetch')} className={toolButton}>
              {busy === 'fetch' ? spinner() : <CloudDownload size={14} />}
            </button>
            <button title="Pull: забрать новые коммиты с сервера (только fast-forward)" disabled={!!busy || !status.upstream} onClick={() => sync('pull')} className={toolButton}>
              {busy === 'pull' ? spinner() : <ArrowDown size={14} />}<span>Pull</span>
              {status.behind > 0 && <span className="rounded-sm bg-accent/20 px-1 font-medium text-accent">{status.behind}</span>}
            </button>
            <button title={status.upstream ? 'Push: отправить коммиты на сервер' : 'Опубликовать ветку на сервере'} disabled={!!busy || !status.branch || !status.remotes.length} onClick={() => sync('push')} className={toolButton}>
              {busy === 'push' ? spinner() : <ArrowUp size={14} />}<span>{status.upstream ? 'Push' : 'Опубликовать'}</span>
              {status.ahead > 0 && <span className="rounded-sm bg-accent/20 px-1 font-medium text-accent">{status.ahead}</span>}
            </button>
          </div>
        </div>

        {agentBusy && <div className="flex shrink-0 items-center gap-2 border-b border-line bg-accent/10 px-3 py-1.5 text-[11px] text-accent">{spinner(12)} Агент сейчас работает в этом репозитории</div>}
        {status.operation && <div className="flex shrink-0 items-center gap-2 border-b border-line bg-warn/10 px-3 py-1.5 text-[11px] text-warn">
          <TriangleAlert size={13} className="shrink-0" />{OPERATION_NAMES[status.operation]}: разрешите конфликты и закоммитьте результат.
        </div>}
        {opError && <div role="alert" className="flex shrink-0 items-start gap-2 border-b border-line bg-bad/10 px-3 py-2 text-xs text-bad">
          <TriangleAlert size={14} className="mt-0.5 shrink-0" />
          <pre className="max-h-48 min-w-0 flex-1 overflow-auto font-sans whitespace-pre-wrap break-words">{opError}</pre>
          <button title="Скрыть" aria-label="Скрыть ошибку" onClick={() => setOpError('')} className="shrink-0 rounded-sm p-0.5 hover:bg-bad/20"><X size={14} /></button>
        </div>}

        <div role="tablist" aria-label="Разделы git" className="flex shrink-0 gap-1 border-b border-line px-2">
          {([['changes', 'Изменения'], ['branches', 'Ветки'], ['history', 'История']] as const).map(([id, label]) => (
            <button key={id} role="tab" aria-selected={tab === id} onClick={() => setTab(id)}
              className={`relative flex items-center px-2.5 py-2 text-xs ${tab === id ? 'text-fg after:absolute after:inset-x-1 after:bottom-0 after:h-0.5 after:rounded-sm after:bg-accent' : 'text-muted hover:text-fg'}`}>
              {label}
              {id === 'changes' && status.total > 0 && <span className="ml-1.5 rounded-full bg-surface2 px-1.5 text-[10px] text-muted">{status.total}</span>}
            </button>
          ))}
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain">
          {tab === 'changes' ? <ChangesView status={status} revision={revision} busy={busy} onStage={stage} onStash={stash} />
            : tab === 'branches' ? <BranchesView key={status.root} root={status.root} branch={status.branch} revision={revision} busy={busy} onCheckout={checkout} onDelete={deleteBranch} />
            : <HistoryView root={status.root} head={`${status.branch}:${status.oid}`} revision={revision} />}
        </div>

        {tab === 'changes' && status.files.length > 0 && <CommitBox status={status} message={message} busy={busy} onMessage={setMessage} onCommit={commit} />}
      </>}
    </section>
  )
}

// ---------- изменения ----------

function ChangesView({ status, revision, busy, onStage, onStash }: {
  status: GitStatus; revision: number; busy: string | null
  onStage: (files: string[], add: boolean) => void
  onStash: (action: 'push' | 'pop' | 'drop', index?: number) => void
}) {
  const conflicts = status.files.filter((f) => f.conflict)
  const staged = status.files.filter((f) => f.staged && !f.conflict)
  const unstaged = status.files.filter((f) => f.unstaged && !f.conflict)
  const stageAll = (files: GitFile[], add: boolean) => {
    const paths = withOrig(files)
    onStage(paths.length > 400 ? [] : paths, add)
  }
  const groupAction = (label: string, run: () => void) =>
    <button disabled={!!busy} onClick={run} className="rounded-sm px-1.5 py-0.5 text-[11px] text-muted hover:bg-surface2 hover:text-fg">{label}</button>
  return <div className="p-1.5">
    {!status.files.length && <div className="flex flex-col items-center gap-2 px-4 py-12 text-center text-sm text-faint">
      <CircleCheck size={28} strokeWidth={1.4} className="text-ok" />Нет незакоммиченных изменений
    </div>}
    {conflicts.length > 0 && <FileGroup title="Конфликты" files={conflicts} staged={false} root={status.root} revision={revision} busy={busy} onStage={onStage}
      action={<span className="text-[11px] text-faint">исправьте и нажмите +</span>} />}
    {staged.length > 0 && <FileGroup title="Подготовлено к коммиту" files={staged} staged root={status.root} revision={revision} busy={busy} onStage={onStage}
      action={groupAction('Убрать все', () => stageAll(staged, false))} />}
    {unstaged.length > 0 && <FileGroup title="Изменения" files={unstaged} staged={false} root={status.root} revision={revision} busy={busy} onStage={onStage}
      action={groupAction('Подготовить все', () => stageAll(unstaged, true))} />}
    {status.truncated && <p className="px-2 py-2 text-[11px] text-warn">Показаны первые {status.files.length} из {status.total} файлов.</p>}

    {(status.files.length > 0 || status.stashes.length > 0) && <section className="mt-3 border-t border-line/60 pt-2">
      <div className="flex items-center gap-2 px-2 py-1">
        <Archive size={13} className="text-faint" />
        <h3 className="flex-1 text-[11px] font-medium tracking-wide text-faint uppercase">Stash{status.stashes.length ? ` · ${status.stashes.length}` : ''}</h3>
        {status.files.length > 0 && groupAction('Спрятать изменения', () => onStash('push'))}
      </div>
      {status.stashes.length === 0 && <p className="px-2 pb-2 text-[11px] text-faint">Спрятанные изменения (вместе с новыми файлами) можно вернуть позже — например, после переключения ветки.</p>}
      {status.stashes.map((s) => <div key={s.index} className="git-row flex items-center gap-2 rounded-md px-2 py-1.5 hover:bg-surface">
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[13px]">{s.subject.replace(/^On [^:]+: /, '')}</span>
          <span className="block text-[11px] text-faint">stash@{`{${s.index}}`} · {ago(s.date)}</span>
        </span>
        {busy === `stash:pop:${s.index}` || busy === `stash:drop:${s.index}` ? spinner() : <>
          <button disabled={!!busy} title="Вернуть изменения и удалить stash (pop)" onClick={() => onStash('pop', s.index)} className="flex shrink-0 items-center gap-1 rounded-md px-2 py-1 text-[11px] text-muted hover:bg-surface2 hover:text-fg"><Undo2 size={13} /> Вернуть</button>
          <button disabled={!!busy} title="Удалить stash" aria-label="Удалить stash" onClick={() => onStash('drop', s.index)} className="git-row-actions shrink-0 rounded-md p-1.5 text-muted hover:bg-surface2 hover:text-bad"><Trash2 size={13} /></button>
        </>}
      </div>)}
    </section>}
  </div>
}

function FileGroup({ title, files, staged, root, revision, busy, onStage, action }: {
  title: string; files: GitFile[]; staged: boolean; root: string; revision: number; busy: string | null
  onStage: (files: string[], add: boolean) => void; action: ReactNode
}) {
  return <section className="mb-2">
    <div className="flex items-center gap-2 px-2 py-1">
      <h3 className="flex-1 text-[11px] font-medium tracking-wide text-faint uppercase">{title} · {files.length}</h3>
      {action}
    </div>
    {files.map((file) => <FileRow key={file.path} file={file} staged={staged} root={root} revision={revision} busy={busy} onStage={onStage} />)}
  </section>
}

function FileRow({ file, staged, root, revision, busy, onStage }: {
  file: GitFile; staged: boolean; root: string; revision: number; busy: string | null
  onStage: (files: string[], add: boolean) => void
}) {
  const [open, setOpen] = useState(false)
  const state = fileState(file, staged)
  const { name, dir } = splitPath(file.path)
  return <div className="git-row">
    <div className="flex items-center gap-1.5 rounded-md px-1.5 hover:bg-surface">
      <button onClick={() => setOpen(!open)} aria-expanded={open} title={file.orig ? `${file.orig} → ${file.path}` : file.path} className="flex min-w-0 flex-1 items-center gap-1.5 py-1.5 text-left">
        <ChevronRight size={13} className={`shrink-0 text-faint transition-transform ${open ? 'rotate-90' : ''}`} />
        <span className={`min-w-0 shrink truncate text-[13px] ${file.y === 'D' || (staged && file.x === 'D') ? 'line-through decoration-faint' : ''}`}>{name}</span>
        {dir && <span className="min-w-0 flex-1 truncate text-[11px] text-faint">{dir}</span>}
      </button>
      <span title={state.label} className={`w-4 shrink-0 text-center font-mono text-xs font-semibold ${state.tone}`}>{state.code}</span>
      <button disabled={!!busy} onClick={() => onStage(withOrig([file]), !staged)} title={staged ? 'Убрать из подготовленных' : file.conflict ? 'Отметить конфликт решённым' : 'Подготовить к коммиту'}
        aria-label={staged ? `Убрать ${file.path} из подготовленных` : `Подготовить ${file.path}`} className="git-row-actions shrink-0 rounded-md p-1.5 text-muted hover:bg-surface2 hover:text-fg">
        {staged ? <Minus size={14} /> : <Plus size={14} />}
      </button>
    </div>
    {open && <FileDiff root={root} file={file} revision={revision} />}
  </div>
}

function FileDiff({ root, file, revision }: { root: string; file: GitFile; revision: number }) {
  const [data, setData] = useState<Diff | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    const controller = new AbortController()
    api<Diff>(`/api/git/diff?${query({ path: root, file: file.path, orig: file.orig, untracked: file.untracked })}`, { signal: controller.signal })
      .then((d) => { setData(d); setError('') })
      .catch((e) => { if (!controller.signal.aborted) setError(e.message) })
    return () => controller.abort()
  }, [root, file.path, file.orig, file.untracked, file.x, file.y, revision])
  const files = useMemo(() => (data ? parsePatch(data.patch) : []), [data])
  if (error) return <p className="px-7 pb-2 text-xs text-bad">{error}</p>
  if (!data) return <div className="flex items-center gap-2 px-7 pb-2 text-xs text-faint">{spinner(13)} Загрузка изменений…</div>
  if (data.directory) return <p className="px-7 pb-2 text-xs text-faint">Новая папка: её файлы ещё не отслеживаются. Подготовьте её к коммиту, чтобы увидеть каждый файл.</p>
  if (!files.length) return <p className="px-7 pb-2 text-xs text-faint">Содержимое не изменилось (например, поменялись только права файла).</p>
  return <div className="mb-2 ml-6 mr-1 space-y-2">
    {files.map((f, i) => <PatchBody key={i} file={f} />)}
    {data.truncated && <p className="text-[11px] text-warn">Изменения слишком большие — показано начало.</p>}
  </div>
}

function CommitBox({ status, message, busy, onMessage, onCommit }: {
  status: GitStatus; message: string; busy: string | null; onMessage: (text: string) => void; onCommit: (all: boolean) => void
}) {
  const staged = status.files.filter((f) => f.staged && !f.conflict).length
  const conflicts = status.files.some((f) => f.conflict)
  const all = staged === 0
  const disabled = !!busy || !message.trim() || (all && conflicts)
  return <form className="shrink-0 border-t border-line bg-surface px-2 pt-2 safe-bottom" onSubmit={(e) => { e.preventDefault(); if (!disabled) onCommit(all) }}>
    <textarea value={message} onChange={(e) => onMessage(e.target.value)} rows={2} aria-label="Сообщение коммита" placeholder="Сообщение коммита (Ctrl+Enter — закоммитить)"
      onKeyDown={(e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); if (!disabled) onCommit(all) } }}
      className="block max-h-48 min-h-14 w-full resize-y rounded-lg border border-line bg-bg px-2.5 py-2 text-[13px] outline-none placeholder:text-faint focus:border-accent/60" />
    <div className="mt-1.5 flex items-center gap-2">
      <span className={`min-w-0 flex-1 truncate text-[11px] ${all && conflicts ? 'text-warn' : 'text-faint'}`}>
        {staged ? `В коммит войдут подготовленные файлы: ${staged}` : conflicts ? 'Сначала разрешите конфликты' : `В коммит войдут все изменения: ${status.total}`}
      </span>
      <button disabled={disabled} className="explorer-primary flex items-center gap-1.5">
        {busy === 'commit' ? spinner() : <GitCommitHorizontal size={15} />}{all ? 'Закоммитить все' : 'Закоммитить'}
      </button>
    </div>
  </form>
}

// ---------- ветки ----------

type Scope = 'L' | 'R' // локальные ветки и ветки только на сервере
const indent = (depth: number) => 6 + depth * 16

function BranchesView({ root, branch, revision, busy, onCheckout, onDelete }: {
  root: string; branch: string | null; revision: number; busy: string | null
  onCheckout: (branch: string, extra?: { track?: string; create?: boolean }) => void
  onDelete: (branch: string) => void
}) {
  const [data, setData] = useState<GitBranches | null>(null)
  const [error, setError] = useState('')
  const [search, setSearch] = useState('')
  useEffect(() => {
    const controller = new AbortController()
    api<GitBranches>(`/api/git/branches?${query({ path: root })}`, { signal: controller.signal })
      .then((d) => { setData(d); setError('') })
      .catch((e) => { if (!controller.signal.aborted) setError(e.message) })
    return () => controller.abort()
  }, [root, branch, revision])
  const needle = search.trim().toLowerCase()
  const local = (data?.local || []).filter((b) => b.name.toLowerCase().includes(needle))
  const remote = (data?.remote || []).filter((b) => !b.local && !b.tracked && b.name.toLowerCase().includes(needle))
  const name = search.trim()
  const canCreate = !!name && !!data && !data.local.some((b) => b.name === name)

  // Ветки feature/x, fix/y лежат в папках. Свёрнутые и раскрытые папки запоминаются для каждого репозитория.
  const storageKey = `git:folders:${root}`
  const [toggled, setToggled] = useState<Record<string, boolean>>(() => {
    const saved = readSaved<Record<string, boolean>>(storageKey, {})
    return saved && typeof saved === 'object' && !Array.isArray(saved) ? saved : {}
  })
  useEffect(() => {
    try { localStorage.setItem(storageKey, JSON.stringify(toggled)) } catch { /* без хранилища папки просто не запоминаются */ }
  }, [storageKey, toggled])
  const remoteNames = new Set((data?.remote || []).map((b) => b.remote))
  const singleRemote = remoteNames.size === 1 ? [...remoteNames][0] : null
  const localTree = branchTree(local, (b) => b.name)
  const remoteTree = branchTree(remote, (b) => (singleRemote ? b.short : b.name))
  const holdsCurrent = (scope: Scope, path: string) => scope === 'L' && !!branch?.startsWith(path)
  // При поиске раскрыто всё; без сохранённого выбора раскрыта только папка текущей ветки.
  const isOpen = (scope: Scope, path: string) => !!needle || (toggled[`${scope}:${path}`] ?? holdsCurrent(scope, path))
  const toggle = (scope: Scope, path: string) => setToggled((t) => ({ ...t, [`${scope}:${path}`]: !isOpen(scope, path) }))
  const collapseAll = (scope: Scope, paths: string[]) => setToggled((t) => ({ ...t, ...Object.fromEntries(paths.map((p) => [`${scope}:${p}`, false])) }))

  const renderTree = <T,>(nodes: BranchNode<T>[], scope: Scope, depth: number, leaf: (item: T, label: string, depth: number) => ReactNode): ReactNode[] =>
    nodes.flatMap((node) => {
      if (node.kind === 'leaf') return [leaf(node.item, node.name, depth)]
      const open = isOpen(scope, node.path)
      const current = holdsCurrent(scope, node.path)
      return [
        <button key={`${scope}:${node.path}`} onClick={() => toggle(scope, node.path)} aria-expanded={open} title={node.path.slice(0, -1)} style={{ paddingLeft: indent(depth) }}
          className="flex w-full min-w-0 items-center gap-1.5 rounded-md py-1.5 pr-2 text-left hover:bg-surface">
          <ChevronRight size={13} className={`shrink-0 text-faint transition-transform ${open ? 'rotate-90' : ''}`} />
          {open ? <FolderOpen size={14} className="shrink-0 text-warn" /> : <Folder size={14} className="shrink-0 text-warn" />}
          <span className={`min-w-0 flex-1 truncate text-[13px] ${current ? 'font-medium text-accent' : ''}`}>{node.name}</span>
          <span title={`Веток: ${node.count}`} className="shrink-0 rounded-full bg-surface2 px-1.5 text-[10px] text-muted">{node.count}</span>
        </button>,
        ...(open ? renderTree(node.children, scope, depth + 1, leaf) : []),
      ]
    })

  const header = <T,>(title: string, scope: Scope, nodes: BranchNode<T>[], top: boolean) => {
    const folders = treeFolders(nodes)
    const anyOpen = !needle && folders.some((p) => isOpen(scope, p))
    return <div className={`flex items-center gap-2 px-2 pb-1 ${top ? 'pt-2' : 'pt-4'}`}>
      <h3 className="min-w-0 flex-1 truncate text-[11px] font-medium tracking-wide text-faint uppercase">{title}</h3>
      {anyOpen && <button onClick={() => collapseAll(scope, folders)} className="shrink-0 rounded-sm px-1.5 py-0.5 text-[11px] text-muted hover:bg-surface2 hover:text-fg">Свернуть всё</button>}
    </div>
  }

  const localLeaf = (b: LocalBranch, label: string, depth: number) => <div key={b.name} style={{ paddingLeft: indent(depth) }} className="git-row flex items-center gap-1 rounded-md pr-1.5 hover:bg-surface">
    <button onClick={() => !b.current && onCheckout(b.name)} disabled={!!busy && !b.current} aria-current={b.current || undefined} title={b.current ? `Текущая ветка ${b.name}` : `Переключиться на ${b.name}`} className="flex min-w-0 flex-1 items-center gap-2 py-1.5 text-left">
      {busy === `checkout:${b.name}` ? spinner() : b.current ? <Check size={14} className="shrink-0 text-accent" /> : <GitBranch size={14} className="shrink-0 text-faint" />}
      <span className="min-w-0 flex-1">
        <span className={`block truncate text-[13px] ${b.current ? 'font-medium text-accent' : ''}`}>{label}</span>
        <span className="block truncate text-[11px] text-faint">{[b.upstream && (b.gone ? `${b.upstream} удалена на сервере` : `→ ${b.upstream}`), ago(b.date), b.subject].filter(Boolean).join(' · ')}</span>
      </span>
    </button>
    {(b.ahead > 0 || b.behind > 0) && <span title="Не отправлено / не получено" className="shrink-0 font-mono text-[11px] text-muted">{b.ahead > 0 && `↑${b.ahead}`}{b.behind > 0 && ` ↓${b.behind}`}</span>}
    {!b.current && <button disabled={!!busy} onClick={() => onDelete(b.name)} title="Удалить ветку" aria-label={`Удалить ветку ${b.name}`} className="git-row-actions shrink-0 rounded-md p-1.5 text-muted hover:bg-surface2 hover:text-bad">
      {busy === `delete:${b.name}` ? spinner(13) : <Trash2 size={13} />}
    </button>}
  </div>

  const remoteLeaf = (b: GitRemoteBranch, label: string, depth: number) => <button key={b.name} disabled={!!busy} onClick={() => onCheckout(b.short, { track: b.name })} title={`${b.name}: создать локальную ветку ${b.short} и переключиться`}
    style={{ paddingLeft: indent(depth) }} className="flex w-full min-w-0 items-center gap-2 rounded-md py-1.5 pr-1.5 text-left hover:bg-surface">
    {busy === `checkout:${b.name}` ? spinner() : <CloudDownload size={14} className="shrink-0 text-faint" />}
    <span className="min-w-0 flex-1">
      <span className="block truncate text-[13px]">{label}</span>
      <span className="block truncate text-[11px] text-faint">{[ago(b.date), b.subject].filter(Boolean).join(' · ')}</span>
    </span>
  </button>

  return <div className="p-1.5">
    <form onSubmit={(e) => e.preventDefault()} className="sticky top-0 z-1 -mx-1.5 -mt-1.5 mb-1 border-b border-line/60 bg-bg p-1.5">
      <label className="flex h-9 items-center gap-2 rounded-lg border border-line bg-surface px-2.5 focus-within:border-accent/60">
        <Search size={14} className="shrink-0 text-faint" />
        <input value={search} onChange={(e) => setSearch(e.target.value)} aria-label="Найти или создать ветку" placeholder="Найти или создать ветку…" className="min-w-0 flex-1 bg-transparent text-[13px] outline-none placeholder:text-faint" />
        {search && <button type="button" title="Очистить" aria-label="Очистить" onClick={() => setSearch('')}><X size={13} /></button>}
      </label>
      {canCreate && <button type="button" disabled={!!busy} onClick={() => onCheckout(name, { create: true })} className="mt-1.5 flex w-full items-center gap-2 rounded-lg border border-dashed border-accent/50 px-2.5 py-2 text-left text-[13px] text-accent hover:bg-accent/10">
        {busy === `checkout:${name}` ? spinner() : <GitBranchPlus size={15} className="shrink-0" />}
        <span className="min-w-0 truncate">Создать ветку «{name}» от {branch ?? 'текущего коммита'} и переключиться</span>
      </button>}
    </form>
    {error && <p className="px-2 py-3 text-xs text-bad whitespace-pre-wrap">{error}</p>}
    {!data && !error && <div className="flex items-center justify-center gap-2 py-10 text-xs text-faint">{spinner()} Загрузка веток…</div>}
    {data && <>
      {header(`Локальные · ${local.length}`, 'L', localTree, true)}
      {renderTree(localTree, 'L', 0, localLeaf)}
      {local.length === 0 && <p className="px-2 py-2 text-xs text-faint">{needle ? 'Нет совпадений' : 'Веток пока нет — сделайте первый коммит'}</p>}
      {(remote.length > 0 || (!needle && data.remote.length > 0)) && <>
        {header(`Только на сервере${singleRemote ? ` · ${singleRemote}` : ''} · ${remote.length}`, 'R', remoteTree, false)}
        {renderTree(remoteTree, 'R', 0, remoteLeaf)}
        {remote.length === 0 && <p className="px-2 py-2 text-xs text-faint">Все ветки сервера уже есть локально</p>}
      </>}
    </>}
  </div>
}

// ---------- история ----------

function HistoryView({ root, head, revision }: { root: string; head: string; revision: number }) {
  const [commits, setCommits] = useState<GitCommit[] | null>(null)
  const [more, setMore] = useState(false)
  const [error, setError] = useState('')
  const [loadingMore, setLoadingMore] = useState(false)
  const [open, setOpen] = useState<string | null>(null)
  useEffect(() => {
    const controller = new AbortController()
    api<{ commits: GitCommit[]; more: boolean }>(`/api/git/log?${query({ path: root })}`, { signal: controller.signal })
      .then((d) => { setCommits(d.commits); setMore(d.more); setError('') })
      .catch((e) => { if (!controller.signal.aborted) setError(e.message) })
    return () => controller.abort()
  }, [root, head, revision])
  const loadMore = async () => {
    if (!commits) return
    setLoadingMore(true)
    try {
      const d = await api<{ commits: GitCommit[]; more: boolean }>(`/api/git/log?${query({ path: root, skip: commits.length })}`)
      setCommits([...commits, ...d.commits])
      setMore(d.more)
    } catch (e: any) { toast(e.message) } finally { setLoadingMore(false) }
  }
  if (error) return <p className="p-3 text-xs text-bad whitespace-pre-wrap">{error}</p>
  if (!commits) return <div className="flex items-center justify-center gap-2 py-10 text-xs text-faint">{spinner()} Загрузка истории…</div>
  if (!commits.length) return <p className="px-4 py-10 text-center text-sm text-faint">Коммитов пока нет</p>
  return <div className="p-1.5">
    {commits.map((c) => <div key={c.hash} className={`rounded-md ${open === c.hash ? 'bg-surface' : ''}`}>
      <button onClick={() => setOpen(open === c.hash ? null : c.hash)} aria-expanded={open === c.hash} className="flex w-full min-w-0 items-start gap-2 rounded-md px-1.5 py-1.5 text-left hover:bg-surface">
        <GitCommitHorizontal size={14} className={`mt-0.5 shrink-0 ${c.unpushed ? 'text-accent' : 'text-faint'}`} />
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[13px]">{c.subject || '(без сообщения)'}</span>
          <span className="flex min-w-0 flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[11px] text-faint">
            <span className="font-mono">{c.short}</span><span>·</span><span className="truncate">{c.author}</span><span>·</span><span>{ago(c.date)}</span>
            {c.unpushed && <span title="Коммит ещё не отправлен на сервер" className="rounded-sm bg-accent/15 px-1 text-accent">не отправлен</span>}
            {c.refs.map((r) => <span key={r} className={`max-w-40 truncate rounded-sm px-1 ${r.startsWith('HEAD') ? 'bg-accent/15 text-accent' : r.startsWith('tag: ') ? 'bg-warn/15 text-warn' : 'bg-surface2 text-muted'}`}>{r.replace(/^HEAD -> /, '')}</span>)}
          </span>
        </span>
      </button>
      {open === c.hash && <CommitDetail root={root} hash={c.hash} />}
    </div>)}
    {more && <button disabled={loadingMore} onClick={loadMore} className="mt-1 flex w-full items-center justify-center gap-2 rounded-md py-2 text-xs text-muted hover:bg-surface hover:text-fg">
      {loadingMore && spinner(13)} Показать ещё
    </button>}
  </div>
}

function CommitDetail({ root, hash }: { root: string; hash: string }) {
  const [data, setData] = useState<GitCommitDetail | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    const controller = new AbortController()
    api<GitCommitDetail>(`/api/git/show?${query({ path: root, commit: hash })}`, { signal: controller.signal })
      .then(setData).catch((e) => { if (!controller.signal.aborted) setError(e.message) })
    return () => controller.abort()
  }, [root, hash])
  const files = useMemo(() => (data ? parsePatch(data.patch) : []), [data])
  const copy = async () => {
    try { await navigator.clipboard.writeText(hash); toast('Хеш коммита скопирован') } catch { toast(hash) }
  }
  if (error) return <p className="px-7 pb-2 text-xs text-bad">{error}</p>
  if (!data) return <div className="flex items-center gap-2 px-7 pb-2 text-xs text-faint">{spinner(13)} Загрузка коммита…</div>
  const body = data.message.split('\n').slice(1).join('\n').trim()
  return <div className="px-2 pb-2 pl-7">
    {body && <p className="mb-2 text-xs whitespace-pre-wrap text-muted">{body}</p>}
    <div className="mb-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-faint">
      <span>{data.author} &lt;{data.email}&gt;</span>
      <span>{new Date(data.date * 1000).toLocaleString('ru-RU')}</span>
      <button onClick={copy} className="flex items-center gap-1 rounded-sm px-1 py-0.5 font-mono hover:bg-surface2 hover:text-fg" title="Скопировать полный хеш"><Copy size={11} />{hash.slice(0, 10)}</button>
      {data.parents.length > 1 && <span className="text-warn">слияние — изменения относительно первого родителя</span>}
    </div>
    <PatchFiles files={files} />
    {data.truncated && <p className="mt-1 text-[11px] text-warn">Коммит слишком большой — показано начало изменений.</p>}
  </div>
}

function PatchFiles({ files }: { files: PatchFile[] }) {
  const [open, setOpen] = useState<Set<number>>(() => new Set(files.length <= 3 ? files.map((_, i) => i) : []))
  if (!files.length) return <p className="text-[11px] text-faint">Файлы не менялись</p>
  const toggle = (i: number) => setOpen((prev) => { const next = new Set(prev); if (next.has(i)) next.delete(i); else next.add(i); return next })
  return <div className="space-y-1">
    <div className="text-[11px] text-faint">Файлов: {files.length} · <span className="text-ok">+{files.reduce((n, f) => n + f.added, 0)}</span> <span className="text-bad">−{files.reduce((n, f) => n + f.removed, 0)}</span></div>
    {files.map((f, i) => <div key={i}>
      <button onClick={() => toggle(i)} aria-expanded={open.has(i)} title={f.oldPath ? `${f.oldPath} → ${f.path}` : f.path} className="flex w-full min-w-0 items-center gap-1.5 rounded-sm px-1 py-1 text-left text-xs hover:bg-surface2">
        <ChevronRight size={12} className={`shrink-0 text-faint transition-transform ${open.has(i) ? 'rotate-90' : ''}`} />
        <span className="min-w-0 flex-1 truncate font-mono text-[11.5px]">{f.oldPath ? `${f.oldPath} → ${f.path}` : f.path}</span>
        <span className="shrink-0 font-mono text-[11px]"><span className="text-ok">+{f.added}</span> <span className="text-bad">−{f.removed}</span></span>
      </button>
      {open.has(i) && <div className="mt-1 mb-2"><PatchBody file={f} /></div>}
    </div>)}
  </div>
}

function PatchBody({ file }: { file: PatchFile }) {
  const [all, setAll] = useState(false)
  if (file.binary) return <p className="text-[11px] text-faint">Двоичный файл — содержимое не показывается.</p>
  if (!file.lines.length) return <p className="text-[11px] text-faint">Без изменений содержимого{file.oldPath ? ' (только переименование)' : ''}.</p>
  const lines = all ? file.lines : file.lines.slice(0, LINE_LIMIT)
  return <div className="overflow-hidden rounded-md border border-line/70 bg-code font-mono text-[12px] leading-[1.5]">
    <div className="overflow-x-auto">
      <div className="w-max min-w-full">
        {lines.map((l, i) => <div key={i} className={l.type === 'add' ? 'bg-add-bg text-add-fg' : l.type === 'del' ? 'bg-del-bg text-del-fg' : l.type === 'hunk' ? 'bg-surface2/50 text-info' : l.type === 'note' ? 'text-faint italic' : 'text-muted'}>
          <span className="inline-block w-5 text-center opacity-60 select-none">{l.type === 'add' ? '+' : l.type === 'del' ? '−' : ''}</span>
          <span className="pr-3 whitespace-pre">{l.text || ' '}</span>
        </div>)}
      </div>
    </div>
    {file.lines.length > LINE_LIMIT && !all && <button onClick={() => setAll(true)} className="w-full border-t border-line/60 px-2 py-1 text-left font-sans text-[11px] text-faint hover:text-fg">Показать все строки ({file.lines.length})</button>}
  </div>
}
