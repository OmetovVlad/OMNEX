import { AlertTriangle, Bot, Building2, ChevronRight, FolderOpen, Loader2, Menu, Plus, Search, Sparkles, User, UsersRound } from '../lib/icons'
import { useEffect, useMemo, useState } from 'react'
import { api } from '../api'
import { baseName, foldPath } from '../lib/format'
import { cliEngine, sessionFolder } from '../lib/sessions'
import { toast, toggleSidebar, useStore } from '../store'
import { SkillEditor, type Skill } from './SkillEditor'
import { AgentEditor } from './AgentEditor'
import { DelegationTeam } from './DelegationTeam'
import {
  getCodexAgentSettings, listAllAgentDefs, saveCodexAgentSettings,
  type AgentDef, type AllAgentDefs, type CodexAgentSettings,
} from '../lib/agent-defs'
import type { Engine } from '../types'

type OrgSkill = { name: string; description: string; path: string }
type All = { user: Skill[]; projects: { cwd: string; skills: Skill[] }[]; org: OrgSkill[] }

function Section({ icon, title, hint, count, children, defaultOpen = true }: {
  icon: React.ReactNode; title: string; hint?: string; count: number; children: React.ReactNode; defaultOpen?: boolean
}) {
  const [open, setOpen] = useState(defaultOpen)
  return (
    <div className="rounded-xl border border-line bg-surface">
      <button onClick={() => setOpen(!open)} className="flex w-full items-center gap-2 px-4 py-3 text-left">
        <ChevronRight size={15} className={`shrink-0 text-faint transition-transform ${open ? 'rotate-90' : ''}`} />
        {icon}
        <span className="min-w-0 flex-1">
          <span className="font-medium">{title}</span>
          {hint && <span className="block truncate text-[11px] text-faint">{hint}</span>}
        </span>
        <span className="text-xs text-faint">{count}</span>
      </button>
      {open && <div className="border-t border-line/60 p-1.5">{children}</div>}
    </div>
  )
}

function Row({ name, description, onClick, readOnly, prefix = '/', note }: { name: string; description: string; onClick?: () => void; readOnly?: boolean; prefix?: string; note?: string }) {
  return (
    <button
      disabled={readOnly}
      onClick={onClick}
      className="block w-full rounded-lg px-3 py-2 text-left hover:bg-surface2 disabled:cursor-default disabled:hover:bg-transparent"
    >
      <div className="font-mono text-[13px]">
        {prefix}{name}{readOnly && <span className="ml-2 font-sans text-xs text-faint">только чтение</span>}
        {note && <span className="ml-2 inline-flex items-center gap-0.5 font-sans text-xs text-warn"><AlertTriangle size={11} /> {note}</span>}
      </div>
      {description && <div className="mt-0.5 line-clamp-2 text-xs text-muted">{description}</div>}
    </button>
  )
}

/** Разделы «Скиллы» и «Агенты» в левой панели: свои скиллы и скиллы организации; субагенты Claude и роли Codex. */
export function Skills({ mode = 'skills' }: { mode?: 'skills' | 'agents' }) {
  const sessions = useStore((s) => s.sessions)
  const engine = cliEngine(useStore((s) => s.engine))
  const [all, setAll] = useState<All | null>(null)
  const [error, setError] = useState('')
  const [q, setQ] = useState('')
  const [editing, setEditing] = useState<{ skill: Skill | null; cwd: string | null } | null>(null)
  const [editingAgent, setEditingAgent] = useState<{ agent: AgentDef | null; cwd: string | null } | null>(null)
  const [agentsTab, setAgentsTab] = useState<'team' | 'defs'>(() => (sessionStorage.getItem('agents-tab') === 'defs' ? 'defs' : 'team'))
  const chooseTab = (tab: 'team' | 'defs') => { sessionStorage.setItem('agents-tab', tab); setAgentsTab(tab) }

  const load = () => api<All>(`/api/skills/all?engine=${engine}`).then(setAll).catch((e) => setError(e.message))
  useEffect(() => {
    let cancelled = false
    setAll(null)
    setError('')
    setEditing(null)
    setEditingAgent(null)
    if (mode !== 'skills') return // раздел «Агенты» грузит свой список сам
    api<All>(`/api/skills/all?engine=${engine}`).then((data) => { if (!cancelled) setAll(data) })
      .catch((e) => { if (!cancelled) setError(e.message) })
    return () => { cancelled = true }
  }, [engine, mode])

  // проекты для «скилла проекта» — из сессий, свежие сверху
  const projects = useMemo(() => {
    const out: string[] = []
    for (const s of sessions) {
      const folder = sessionFolder(s)
      if ((s.engine || 'claude') === engine && folder && !out.some((x) => foldPath(x) === foldPath(folder))) out.push(folder)
    }
    return out
  }, [sessions, engine])

  const f = q.trim().toLowerCase()
  const match = (s: { name: string; description: string }) => !f || s.name.toLowerCase().includes(f) || s.description.toLowerCase().includes(f)

  return (
    <div className="flex h-full min-w-0 flex-1 flex-col">
      <header className="pt-safe flex h-12 shrink-0 items-center gap-2 border-b border-line/60 px-2 md:px-4">
        <button className="rounded-md p-1.5 text-muted hover:bg-surface2 md:hidden" onClick={() => toggleSidebar(true)}>
          <Menu size={19} />
        </button>
        {mode === 'agents' ? <Bot size={16} className="text-accent" /> : <Sparkles size={16} className="text-accent" />}
        <div className="min-w-0 flex-1">
          <div className="text-[14px] font-medium">{mode === 'agents' ? 'Агенты' : 'Скиллы'}</div>
          <div className="truncate text-[11px] text-faint">
            {mode === 'agents'
              ? agentsTab === 'team' ? 'Кому ведущий агент поручает работу' : engine === 'codex' ? 'Codex · роли субагентов' : 'Claude Code · субагенты'
              : engine === 'codex' ? 'Codex · личные и проектные' : 'Claude Code и Desktop'}
          </div>
        </div>
        {!(mode === 'agents' && agentsTab === 'team') && <button
          onClick={() => (mode === 'agents' ? setEditingAgent({ agent: null, cwd: null }) : setEditing({ skill: null, cwd: null }))}
          className="flex items-center gap-1.5 rounded-lg bg-accent px-3 py-1.5 text-sm font-medium text-on-accent hover:bg-accent-hi"
        >
          <Plus size={15} /> Новый
        </button>}
      </header>

      {mode === 'agents' && (
        <div className="flex shrink-0 gap-1.5 overflow-x-auto border-b border-line/60 px-2 py-2 md:px-4" role="tablist">
          {([['team', UsersRound, 'Исполнители проектов'], ['defs', Bot, engine === 'codex' ? 'Роли Codex' : 'Субагенты Claude']] as const).map(([id, Icon, label]) => (
            <button key={id} type="button" role="tab" aria-selected={agentsTab === id} onClick={() => chooseTab(id)}
              className="tab-pill">
              <Icon size={14} /> {label}
            </button>
          ))}
        </div>
      )}

      {mode === 'agents' && agentsTab === 'team' && <TeamView />}

      {mode === 'agents' && agentsTab === 'defs' && (
        <AgentsView engine={engine} projects={projects} q={q} setQ={setQ} onEdit={(agent, cwd) => setEditingAgent({ agent, cwd })}
          editing={editingAgent} onCloseEditor={() => setEditingAgent(null)} />
      )}

      {mode === 'skills' && <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto layout-content space-y-3 px-4 py-5 max-md:pb-[calc(1.25rem+var(--sab))] md:px-6">
          <div className="flex items-center gap-2 rounded-lg border border-line bg-surface px-3 py-2 focus-within:border-faint">
            <Search size={14} className="text-faint" />
            <input className="w-full bg-transparent text-sm outline-none placeholder:text-faint" placeholder="Поиск скилла" value={q} onChange={(e) => setQ(e.target.value)} />
          </div>

          {!all && !error && <div className="flex justify-center py-16 text-faint"><Loader2 className="animate-spin" /></div>}
          {error && <div className="py-10 text-center text-sm text-bad">{error}</div>}

          {all && (
            <>
              <Section icon={<User size={15} className="shrink-0 text-accent" />} title="Личные" hint={engine === 'codex' ? '~/.agents/skills · также доступны скиллы из ~/.codex/skills' : '~/.claude/skills — во всех проектах'} count={all.user.length}>
                {all.user.filter(match).map((s) => (
                  <Row key={s.path} prefix={engine === 'codex' ? '$' : '/'} name={s.name} description={s.description} readOnly={s.readOnly} onClick={() => setEditing({ skill: s, cwd: null })} />
                ))}
                {all.user.length === 0 && (
                  <div className="px-3 py-3 text-sm text-faint">
                    Пока пусто. Скилл — это инструкции, которые {engine === 'codex' ? 'Codex' : 'Claude'} подключает сам, когда задача подходит под описание, или по команде «{engine === 'codex' ? '$имя' : '/имя'}».
                    <button onClick={() => setEditing({ skill: null, cwd: null })} className="mt-2 block text-accent hover:underline">Создать первый скилл</button>
                  </div>
                )}
              </Section>

              {all.projects.map((p) => (
                <Section key={p.cwd} icon={<FolderOpen size={15} className="shrink-0 text-accent" />} title={baseName(p.cwd)} hint={`${p.cwd}\\${engine === 'codex' ? '.agents' : '.claude'}\\skills`} count={p.skills.length}>
                  {p.skills.filter(match).map((s) => (
                    <Row key={s.path} prefix={engine === 'codex' ? '$' : '/'} name={s.name} description={s.description} onClick={() => setEditing({ skill: s, cwd: p.cwd })} />
                  ))}
                </Section>
              ))}

              {all.org.length > 0 && (
                <Section icon={<Building2 size={15} className="shrink-0 text-faint" />} title="Организации" hint="из claude.ai — только просмотр" count={all.org.length} defaultOpen={false}>
                  {all.org.filter(match).map((s) => <Row key={s.name} name={s.name} description={s.description} readOnly />)}
                </Section>
              )}
            </>
          )}
        </div>
      </div>}

      {editing && (
        <SkillEditor
          key={engine}
          engine={engine}
          skill={editing.skill}
          cwd={editing.cwd}
          projects={projects}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null)
            load()
          }}
        />
      )}
    </div>
  )
}

/** Вкладка «Агенты»: субагенты Claude / роли Codex — личные и по проектам, плюс настройки Codex. */
function AgentsView({ engine, projects, q, setQ, onEdit, editing, onCloseEditor }: {
  engine: Engine
  projects: string[]
  q: string
  setQ: (v: string) => void
  onEdit: (agent: AgentDef | null, cwd: string | null) => void
  editing: { agent: AgentDef | null; cwd: string | null } | null
  onCloseEditor: () => void
}) {
  const [all, setAll] = useState<AllAgentDefs | null>(null)
  const [error, setError] = useState('')
  const load = () => listAllAgentDefs(engine).then(setAll).catch((e) => setError(e.message))
  useEffect(() => {
    let cancelled = false
    setAll(null)
    setError('')
    listAllAgentDefs(engine).then((data) => { if (!cancelled) setAll(data) }).catch((e) => { if (!cancelled) setError(e.message) })
    return () => { cancelled = true }
  }, [engine])
  const codex = engine === 'codex'
  const f = q.trim().toLowerCase()
  const match = (a: AgentDef) => !f || a.name.toLowerCase().includes(f) || a.description.toLowerCase().includes(f)
  const note = (a: AgentDef) => (a.error ? 'ошибка' : a.trusted === false ? 'проект не доверен' : a.source === 'config' ? 'config.toml' : undefined)

  return (
    <div className="min-h-0 flex-1 overflow-y-auto">
      <div className="mx-auto layout-content space-y-3 px-4 py-5 max-md:pb-[calc(1.25rem+var(--sab))] md:px-6">
        {codex && <CodexSettings />}
        <div className="flex items-center gap-2 rounded-lg border border-line bg-surface px-3 py-2 focus-within:border-faint">
          <Search size={14} className="text-faint" />
          <input className="w-full bg-transparent text-sm outline-none placeholder:text-faint" placeholder="Поиск агента" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>

        {!all && !error && <div className="flex justify-center py-16 text-faint"><Loader2 className="animate-spin" /></div>}
        {error && <div className="py-10 text-center text-sm text-bad">{error}</div>}

        {all && (
          <>
            <Section icon={<User size={15} className="shrink-0 text-accent" />} title="Личные" hint={codex ? '~/.codex/agents — для всех аккаунтов Codex' : '~/.claude/agents — во всех проектах'} count={all.user.length}>
              {all.user.filter(match).map((a) => (
                <Row key={`${a.path}:${a.name}`} prefix="" name={a.name} description={a.error || a.description} readOnly={a.readOnly} note={note(a)} onClick={() => onEdit(a, null)} />
              ))}
              {all.user.length === 0 && (
                <div className="px-3 py-3 text-sm text-faint">
                  {codex
                    ? 'Пока пусто. Роль задаёт инструкции, модель и песочницу субагента. Codex выбирает роль, когда запускает субагента, — явно, если попросить «запусти субагента с ролью …».'
                    : 'Пока пусто. Субагент — помощник со своим промптом, моделью и инструментами. Claude поручает ему задачи сам по описанию или по «@agent-имя».'}
                  <button onClick={() => onEdit(null, null)} className="mt-2 block text-accent hover:underline">Создать первого агента</button>
                </div>
              )}
            </Section>

            {all.projects.map((p) => (
              <Section
                key={p.cwd}
                icon={<FolderOpen size={15} className="shrink-0 text-accent" />}
                title={baseName(p.cwd)}
                hint={`${p.cwd}\\${codex ? '.codex' : '.claude'}\\agents${p.trusted === false ? ' · проект не доверен в Codex — роли не загрузятся' : ''}`}
                count={p.agents.length}
              >
                {p.agents.filter(match).map((a) => (
                  <Row key={`${a.path}:${a.name}`} prefix="" name={a.name} description={a.error || a.description} readOnly={a.readOnly} note={note(a)} onClick={() => onEdit(a, p.cwd)} />
                ))}
              </Section>
            ))}
          </>
        )}
      </div>

      {editing && (
        <AgentEditor
          key={engine}
          engine={engine}
          agent={editing.agent}
          cwd={editing.cwd}
          projects={projects}
          onClose={onCloseEditor}
          onSaved={() => {
            onCloseEditor()
            load()
          }}
        />
      )}
    </div>
  )
}

/** Настройки мультиагентности Codex: секция [agents] в config.toml (общая для аккаунтов Codex). */
function CodexSettings() {
  const [s, setS] = useState<CodexAgentSettings | null>(null)
  const [threads, setThreads] = useState('')
  const [depth, setDepth] = useState('')
  const [busy, setBusy] = useState(false)
  const show = (v: number | null) => (v == null ? '' : String(v))
  const apply = (v: CodexAgentSettings) => {
    setS(v)
    setThreads(show(v.max_threads))
    setDepth(show(v.max_depth))
  }
  useEffect(() => { getCodexAgentSettings().then(apply).catch((e) => toast(e.message)) }, [])
  const num = (v: string) => (v.trim() ? Number(v) : null)
  const save = async (enabled: boolean) => {
    setBusy(true)
    try {
      apply(await saveCodexAgentSettings({ enabled, max_threads: num(threads), max_depth: num(depth) }))
      toast('Настройки субагентов Codex сохранены')
    } catch (e: any) {
      toast(e.message)
    } finally {
      setBusy(false)
    }
  }
  if (!s) return null
  const dirty = threads !== show(s.max_threads) || depth !== show(s.max_depth)
  const field = 'mt-1 block w-24 rounded-lg border border-line bg-bg px-2 py-1 text-sm text-fg outline-none placeholder:text-faint focus:border-faint'
  return (
    <div className="rounded-xl border border-line bg-surface px-4 py-3">
      <label className="flex cursor-pointer items-start gap-2">
        <input type="checkbox" className="mt-0.5 h-4 w-4 shrink-0 accent-accent" disabled={busy} checked={s.enabled} onChange={(e) => save(e.target.checked)} />
        <span className="min-w-0 flex-1">
          <span className="text-sm font-medium">Субагенты Codex</span>
          <span className="block text-[11px] text-faint">
            {s.enabled ? 'Codex может запускать субагентов' : 'Выключены — Codex не запускает субагентов'}
            {' · [agents] в config.toml'}{s.accounts ? ` · и в аккаунтах Codex: ${s.accounts}` : ''}
          </span>
        </span>
      </label>
      {s.enabled && (
        <div className="mt-3 flex flex-wrap items-end gap-3 text-xs text-muted">
          <label className="block">
            Одновременно, не больше
            <input className={field} inputMode="numeric" placeholder="авто" value={threads} onChange={(e) => setThreads(e.target.value.replace(/\D/g, ''))} />
          </label>
          <label className="block">
            Глубина вложенности
            <input className={field} inputMode="numeric" placeholder="авто" value={depth} onChange={(e) => setDepth(e.target.value.replace(/\D/g, ''))} />
          </label>
          <button disabled={busy || !dirty} onClick={() => save(true)} className="rounded-lg bg-accent px-3 py-1.5 text-sm font-medium text-on-accent hover:bg-accent-hi disabled:opacity-40">Сохранить</button>
          <span className="basis-full text-[11px] text-faint">Пусто — значение Codex по умолчанию. Изменения действуют с нового хода чата.</span>
        </div>
      )}
    </div>
  )
}

/** Вкладка «Исполнители проектов»: выбор папки и настройка её исполнителей. */
function TeamView() {
  const sessions = useStore((s) => s.sessions)
  const current = useStore((s) => s.current)
  const roots = useStore((s) => s.meta?.roots)
  const views = useStore((s) => s.views)
  const knownProjects = useStore((s) => s.projects)
  const knownFolders = useStore((s) => s.knownFolders)
  // сначала папка открытого чата, затем недавние чаты, затем папки проектов и корни PROJECT_ROOTS
  const projects = useMemo(() => {
    const out: string[] = []
    const add = (folder: string | null | undefined) => {
      if (folder && !out.some((x) => foldPath(x) === foldPath(folder))) out.push(folder)
    }
    add(sessionFolder(sessions.find((s) => s.id === current)))
    for (const v of Object.values(views)) add(sessionFolder(v))
    for (const s of sessions) if (!s.job) add(sessionFolder(s))
    for (const p of knownProjects) for (const f of p.folders) add(f.path)
    for (const p of knownFolders) if (!p.root) add(p.path)
    return out
  }, [sessions, current, views, knownProjects, knownFolders])
  const [cwd, setCwd] = useState<string | null>(null)
  const selected = cwd ?? projects[0] ?? null
  return (
    <div className="min-h-0 flex-1 overflow-y-auto">
      <div className="mx-auto layout-content space-y-3 px-4 py-5 max-md:pb-[calc(1.25rem+var(--sab))] md:px-6">
        <div className="rounded-xl border border-line bg-surface px-4 py-3 text-sm text-muted">
          Исполнитель — это другой аккаунт или более дешёвая модель Claude либо Codex. Ведущий агент в чате этого проекта
          сам поручает ему часть задачи и проверяет результат. Ход исполнителя виден в панели «Задачи сессии».
        </div>
        <label className="block text-xs text-muted">
          Проект
          <select value={selected ?? ''} onChange={(e) => setCwd(e.target.value)} disabled={!projects.length}
            className="mt-1 block w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-fg">
            {projects.map((p) => <option key={p} value={p}>{baseName(p)} — {p}</option>)}
          </select>
        </label>
        {!projects.length && <div className="text-sm text-faint">Откройте чат с папкой проекта{roots?.length ? ` (например, в ${roots[0]})` : ''} — проект появится здесь.</div>}
        {selected && <div className="rounded-xl border border-line bg-surface p-3"><DelegationTeam key={selected} cwd={selected} bare /></div>}
      </div>
    </div>
  )
}
