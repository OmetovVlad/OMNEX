import { AlertTriangle, Bot, FolderOpen, Gauge, Loader2, MessageSquarePlus, Pencil, Plug, Plus, RefreshCw, Search, Send, Sparkles, User } from '../lib/icons'
import { api } from '../api'
import { SkillEditor, type Skill } from './SkillEditor'
import { AgentEditor } from './AgentEditor'
import { DelegationTeam } from './DelegationTeam'
import { agentMention, listAgentDefs, SCOPE_LABEL, type AgentDef } from '../lib/agent-defs'
import { McpManager } from './McpManager'
import { Window } from './Window'
import { useEffect, useMemo, useState } from 'react'
import { baseName, tokens } from '../lib/format'
import { cliEngine } from '../lib/sessions'
import { compactSession, loadCaps, toast, useStore } from '../store'
import type { Caps, Command } from '../types'

type Tab = 'skills' | 'agents' | 'mcp' | 'context'

const MCP_STATUS: Record<string, [string, string]> = {
  configured: ['text-info', 'настроен'],
  connected: ['text-ok', 'подключён'],
  pending: ['text-warn', 'подключается'],
  'needs-auth': ['text-warn', 'нужен вход'],
  failed: ['text-bad', 'ошибка'],
  disabled: ['text-faint', 'выключен'],
}

const CTX_COLORS: Record<string, string> = {
  system_prompt: 'bg-info',
  system_tools: 'bg-faint',
  mcp_tools: 'bg-plan',
  skills: 'bg-warn',
  memory_files: 'bg-ok',
  messages: 'bg-accent',
}

const CTX_NAMES: Record<string, string> = {
  system_prompt: 'Системный промпт',
  system_tools: 'Встроенные инструменты',
  system_tools_deferred: 'Отложенные инструменты',
  mcp_tools: 'Инструменты MCP',
  skills: 'Скиллы',
  memory_files: 'Файлы памяти (CLAUDE.md)',
  messages: 'Сообщения',
  autocompact_buffer: 'Резерв для автосжатия',
  free_space: 'Свободно',
}

/** Разделы: свои и плагинные скиллы сверху, встроенные команды — ниже. */
export function groupCommands(list: Command[]) {
  return {
    custom: list.filter((c) => !c.builtin),
    builtin: list.filter((c) => c.builtin),
  }
}

function CommandRow({ c, prefix = '/', onPick }: { c: Command; prefix?: string; onPick: (c: Command) => void }) {
  const [plugin, name] = c.name.includes(':') ? c.name.split(':', 2) : [null, c.name]
  return (
    <button onClick={() => onPick(c)} className="block w-full rounded-lg px-3 py-2 text-left hover:bg-surface2">
      <div className="flex flex-wrap items-baseline gap-x-2">
        <span className="font-mono text-[13px] text-fg">{prefix}{name}</span>
        {c.argumentHint && <span className="font-mono text-[11px] text-faint">{c.argumentHint}</span>}
        {plugin && <span className="rounded-sm bg-surface2 px-1.5 text-[10px] text-muted">{plugin}</span>}
      </div>
      {c.description && <div className="mt-0.5 line-clamp-2 text-xs text-muted">{c.description.replace(/^\([^)]*\)\s*/, '')}</div>}
    </button>
  )
}

export function CapsPanel({ sid, onClose, onInsert }: { sid: string; onClose: () => void; onInsert: (text: string) => void }) {
  const [tab, setTab] = useState<Tab>('skills')
  const [caps, setCaps] = useState<Caps | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [q, setQ] = useState('')
  const cwd = useStore((s) => s.views[sid]?.cwd || s.drafts[sid]?.cwd || null)
  const busy = useStore((s) => !!(s.views[sid]?.state.running || s.views[sid]?.state.compacting))
  const supportsDelegation = useStore((s) => s.meta?.supports_delegation)
  const sessionEngine = useStore((s) => s.views[sid]?.engine || s.sessions.find((x) => x.id === sid)?.engine || s.engine)
  const isApi = sessionEngine === 'api'
  const engine = cliEngine(sessionEngine)
  const agent = isApi ? 'API-провайдера' : engine === 'codex' ? 'Codex' : 'Claude'
  const prefix = !isApi && engine === 'codex' ? '$' : '/'
  const [mine, setMine] = useState<Skill[]>([])
  const [editing, setEditing] = useState<Skill | null | 'new'>(null)
  const loadMine = () => api<Skill[]>(`/api/skills?engine=${engine}&cwd=${encodeURIComponent(cwd || '')}`).then(setMine).catch(() => {})
  useEffect(() => { if (!isApi) loadMine() }, [cwd, engine, isApi])
  const [myAgents, setMyAgents] = useState<AgentDef[]>([])
  const [editingAgent, setEditingAgent] = useState<AgentDef | null | 'new'>(null)
  const loadAgents = () => listAgentDefs(engine, cwd).then(setMyAgents).catch(() => {})
  useEffect(() => { if (!isApi) loadAgents() }, [cwd, engine, isApi])
  const assign = (name: string) => {
    onInsert(agentMention(engine, name))
    onClose()
  }

  const load = (force = false) => {
    setLoading(true)
    setError('')
    loadCaps(sid, force).then(setCaps).catch((e) => setError(e.message)).finally(() => setLoading(false))
  }
  useEffect(() => load(), [sid])

  const cmds = useMemo(() => {
    const list = caps?.commands || []
    const f = q.trim().toLowerCase()
    return groupCommands(f ? list.filter((c) => c.name.toLowerCase().includes(f) || c.description.toLowerCase().includes(f)) : list)
  }, [caps, q])

  const pick = (c: Command) => {
    onInsert(`${prefix}${c.name} `)
    onClose()
  }

  const tabs: [Tab, typeof Sparkles, string, number | null][] = [
    ['skills', Sparkles, 'Скиллы', caps ? caps.commands.length : null],
    ['agents', Bot, 'Агенты', caps ? caps.agents.length : null],
    ['mcp', Plug, 'MCP', caps ? caps.mcp.length : null],
    ['context', Gauge, 'Контекст', null],
  ]

  const ctx = caps?.context
  const used = (ctx?.categories || []).filter((c) => c.kind === 'used')

  return (
    <Window id="caps" title={`Возможности ${agent}`} subtitle={cwd ? baseName(cwd) : 'без папки проекта'} icon={<Sparkles size={16} />}
      size={{ w: 680, h: 640 }} min={{ w: 420, h: 320 }} onClose={onClose}
      actions={<button title="Обновить" aria-label="Обновить" onClick={() => load(true)} className="window-btn"><RefreshCw size={14} className={loading ? 'animate-spin' : ''} /></button>}>
        <div className="flex gap-1 overflow-x-auto border-b border-line/60 px-2 py-1.5">
          {tabs.filter(([id]) => !isApi || id === 'skills' || id === 'context').map(([id, Icon, label, n]) => (
            <button
              key={id}
              onClick={() => setTab(id)}
              className={`flex shrink-0 items-center gap-1.5 rounded-lg px-3 py-1.5 text-sm ${tab === id ? 'bg-surface2 text-fg' : 'text-muted hover:text-fg'}`}
            >
              <Icon size={14} /> {label}
              {n !== null && <span className="text-xs text-faint">{n}</span>}
            </button>
          ))}
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto px-2 py-2 max-md:pb-safe">
          {!caps && loading && (
            <div className="flex flex-col items-center gap-2 py-16 text-sm text-faint">
              <Loader2 className="animate-spin" /> Загружаю возможности {agent}…
            </div>
          )}
          {error && <div className="px-3 py-10 text-center text-sm text-bad">{error}</div>}

          {tab === 'skills' && !isApi && (
            <div className="mb-2 rounded-xl border border-line/70 p-2">
              <div className="flex items-center gap-2 px-1 pb-1">
                <span className="flex-1 text-xs font-medium text-faint">Мои скиллы</span>
                <button onClick={() => setEditing('new')} className="flex items-center gap-1 rounded-md bg-accent px-2.5 py-1 text-xs font-medium text-on-accent hover:bg-accent-hi">
                  <Plus size={13} /> Создать
                </button>
              </div>
              {mine.map((m) => (
                <div key={m.path} className="group flex items-start gap-2 rounded-lg px-2 py-1.5 hover:bg-surface2">
                  {m.scope === 'user' ? <User size={13} className="mt-1 shrink-0 text-faint" /> : <FolderOpen size={13} className="mt-1 shrink-0 text-faint" />}
                  <button className="min-w-0 flex-1 text-left" onClick={() => { onInsert(`${prefix}${m.name} `); onClose() }}>
                    <div className="font-mono text-[13px]">{prefix}{m.name}</div>
                    <div className="line-clamp-1 text-xs text-muted">{m.description}</div>
                  </button>
                  {!m.readOnly && <button title="Изменить" onClick={() => setEditing(m)} className="rounded-sm p-1 text-faint hover:bg-line hover:text-fg"><Pencil size={13} /></button>}
                </div>
              ))}
              {mine.length === 0 && <div className="px-2 py-1.5 text-xs text-faint">Своих скиллов пока нет. {agent} подключает скилл по описанию задачи или по команде «{prefix}имя».</div>}
              <button
                onClick={() => {
                  onInsert(`Помоги создать новый скилл ${agent}. Задача скилла: `)
                  onClose()
                }}
                className="mt-1 flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-xs text-muted hover:bg-surface2 hover:text-fg"
              >
                <MessageSquarePlus size={13} className="shrink-0" /> Описать словами — {agent} напишет скилл сам
              </button>
            </div>
          )}
          {editing && (
            <SkillEditor
              engine={engine}
              skill={editing === 'new' ? null : editing}
              cwd={cwd}
              onClose={() => setEditing(null)}
              onSaved={() => {
                setEditing(null)
                loadMine()
                load(true)
              }}
            />
          )}
          {caps && tab === 'skills' && (
            <>
              <div className="mx-1 mb-2 flex items-center gap-2 rounded-lg border border-line px-3 py-2 focus-within:border-faint">
                <Search size={14} className="text-faint" />
                <input className="w-full bg-transparent text-sm outline-none placeholder:text-faint" placeholder="Поиск скилла или команды" value={q} onChange={(e) => setQ(e.target.value)} />
              </div>
              {cmds.custom.length > 0 && <div className="px-3 pt-1 pb-1 text-xs font-medium text-faint">{isApi ? 'Локальные скиллы' : 'Скиллы и плагины'}</div>}
              {cmds.custom.map((c) => <CommandRow key={c.name} c={c} prefix={prefix} onPick={pick} />)}
              {cmds.builtin.length > 0 && <div className="px-3 pt-3 pb-1 text-xs font-medium text-faint">Встроенные команды</div>}
              {cmds.builtin.map((c) => <CommandRow key={c.name} c={c} onPick={pick} />)}
              <div className="px-3 py-3 text-xs text-faint">В поле ввода начните с «{prefix}» — появится список скиллов.</div>
            </>
          )}

          {tab === 'agents' && cwd && supportsDelegation && (
            <DelegationTeam key={cwd} cwd={cwd} onInsert={(text) => { onInsert(text); onClose() }} />
          )}
          {tab === 'agents' && (
            <div className="mb-2 rounded-xl border border-line/70 p-2">
              <div className="flex items-center gap-2 px-1 pb-1">
                <span className="flex-1 text-xs font-medium text-faint">{engine === 'codex' ? 'Мои роли субагентов' : 'Мои агенты'}</span>
                <button onClick={() => setEditingAgent('new')} className="flex items-center gap-1 rounded-md bg-accent px-2.5 py-1 text-xs font-medium text-on-accent hover:bg-accent-hi">
                  <Plus size={13} /> Создать
                </button>
              </div>
              {myAgents.map((a) => (
                <div key={`${a.path}:${a.name}`} className="group flex items-start gap-2 rounded-lg px-2 py-1.5 hover:bg-surface2">
                  {a.scope === 'user' ? <User size={13} className="mt-1 shrink-0 text-faint" /> : <FolderOpen size={13} className="mt-1 shrink-0 text-faint" />}
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-baseline gap-x-2">
                      <span className="font-mono text-[13px]">{a.name}</span>
                      <span className="rounded-sm bg-surface2 px-1.5 text-[10px] text-muted group-hover:bg-line">{SCOPE_LABEL[a.scope]}{a.source === 'config' ? ' · config.toml' : ''}</span>
                      {(a.error || a.trusted === false) && (
                        <span title={a.error || 'Проект не доверен в Codex — роль не загрузится'} className="flex items-center gap-0.5 text-[10px] text-warn">
                          <AlertTriangle size={11} /> {a.error ? 'ошибка' : 'не доверен'}
                        </span>
                      )}
                    </div>
                    <div className="line-clamp-1 text-xs text-muted">{a.description}</div>
                  </div>
                  {!a.error && <button title="Поручить задачу" onClick={() => assign(a.name)} className="flex shrink-0 items-center gap-1 rounded-sm px-1.5 py-1 text-xs text-muted hover:bg-line hover:text-fg"><Send size={12} /> Поручить</button>}
                  {!a.readOnly && <button title="Изменить" onClick={() => setEditingAgent(a)} className="rounded-sm p-1 text-faint hover:bg-line hover:text-fg"><Pencil size={13} /></button>}
                </div>
              ))}
              {myAgents.length === 0 && (
                <div className="px-2 py-1.5 text-xs text-faint">
                  {engine === 'codex'
                    ? 'Своих ролей пока нет. Роль — инструкции, модель и песочница для субагента, которого Codex запускает по задаче.'
                    : 'Своих агентов пока нет. Субагент — отдельный помощник со своим промптом и инструментами, Claude поручает ему задачи сам или по «@agent-имя».'}
                </div>
              )}
              <button
                onClick={() => {
                  onInsert(engine === 'codex'
                    ? 'Помоги создать роль субагента Codex (файл ~/.codex/agents/<имя>.toml с name, description, developer_instructions). Задача роли: '
                    : 'Помоги создать субагента Claude Code (файл ~/.claude/agents/<имя>.md). Задача агента: ')
                  onClose()
                }}
                className="mt-1 flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-xs text-muted hover:bg-surface2 hover:text-fg"
              >
                <MessageSquarePlus size={13} className="shrink-0" /> Описать словами — {agent} создаст агента сам
              </button>
            </div>
          )}
          {editingAgent && (
            <AgentEditor
              engine={engine}
              agent={editingAgent === 'new' ? null : editingAgent}
              cwd={cwd}
              onClose={() => setEditingAgent(null)}
              onSaved={() => {
                setEditingAgent(null)
                loadAgents()
                load(true)
              }}
            />
          )}
          {caps && tab === 'agents' && (
            <>
              {caps.agents.length > 0 && <div className="px-3 pt-1 pb-1 text-xs font-medium text-faint">Доступны в этом чате</div>}
              {caps.agents.map((a) => (
                <div key={a.name} className="group flex items-start gap-2 rounded-lg px-3 py-2 hover:bg-surface2">
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2 text-sm font-medium"><Bot size={14} className="shrink-0 text-accent" /> <span className="truncate">{a.name}</span></div>
                    {a.description && <div className="mt-0.5 line-clamp-3 text-xs text-muted">{a.description}</div>}
                  </div>
                  <button title="Поручить задачу" onClick={() => assign(a.name)} className="flex shrink-0 items-center gap-1 rounded-sm px-1.5 py-1 text-xs text-muted hover:bg-line hover:text-fg"><Send size={12} /> Поручить</button>
                </div>
              ))}
              {caps.agents.length === 0 && engine === 'codex' && caps.supports_agents === false && (
                <div className="px-3 py-3 text-xs text-warn">Субагенты Codex выключены ([agents] enabled = false) — включите их в разделе «Скиллы → Агенты».</div>
              )}
              <div className="px-3 py-3 text-xs text-faint">
                {engine === 'codex'
                  ? 'Codex сам решает, когда запустить субагента; роль выбирает, если попросить явно — кнопка «Поручить» вставит такую просьбу.'
                  : 'Claude сам решает, когда поручить работу агенту. «Поручить» вставит «@agent-имя» — так Claude вызовет именно этого агента.'}
              </div>
            </>
          )}

          {tab === 'mcp' && engine === 'codex' && <McpManager onChanged={() => load(true)} />}
          {caps && tab === 'mcp' && engine !== 'codex' && (
            <>
              {caps.mcp.length === 0 && <div className="px-3 py-10 text-center text-sm text-faint">MCP-серверы не настроены</div>}
              {[...caps.mcp].sort((a, b) => (a.status === 'connected' ? -1 : 0) - (b.status === 'connected' ? -1 : 0)).map((s) => {
                const [cls, label] = MCP_STATUS[s.status] || ['text-faint', s.status]
                return (
                  <div key={s.name} className="rounded-lg px-3 py-2.5">
                    <div className="flex items-center gap-2">
                      <span className={`h-2 w-2 shrink-0 rounded-full ${cls.replace('text-', 'bg-')}`} />
                      <span className="min-w-0 flex-1 truncate text-sm">{s.name.replace(/^plugin:/, '')}</span>
                      <span className={`shrink-0 text-xs ${cls}`}>{label}</span>
                    </div>
                    <div className="mt-0.5 pl-4 text-[11px] text-faint">
                      {[s.source === 'plugin' ? 'из плагина' : s.scope, s.transport, s.tools ? `${s.tools} инструментов` : null].filter(Boolean).join(' · ')}
                    </div>
                    {s.error && <div className="mt-0.5 pl-4 text-[11px] text-bad">{s.error}</div>}
                  </div>
                )
              })}
              {caps.mcp.some((s) => s.status === 'needs-auth') && (
                <div className="px-3 py-3 text-xs text-faint">Серверам с пометкой «нужен вход» требуется авторизация — её проходят один раз в Claude Desktop или командой /mcp в терминале.</div>
              )}
            </>
          )}

          {caps && tab === 'context' && ctx && (
            <div className="space-y-4 px-2 py-2">
              <div>
                <div className="mb-1.5 flex items-baseline justify-between">
                  <span className="text-sm font-medium">{ctx.percentage == null ? 'Контекст последнего ответа' : `Занято ${ctx.percentage}%`}</span>
                  <span className="text-xs text-faint">{ctx.total == null ? 'Нет данных' : `${tokens(ctx.total)} токенов`}{ctx.max ? ` из ${tokens(ctx.max)}` : ''}</span>
                </div>
                <div className="flex h-3 overflow-hidden rounded-full bg-surface2">
                  {used.map((c) => (
                    <div key={c.id} title={`${CTX_NAMES[c.id] || c.name}: ${tokens(c.tokens)}`} className={CTX_COLORS[c.id] || 'bg-muted'} style={{ width: `${(c.tokens / (ctx.max || 1)) * 100}%` }} />
                  ))}
                </div>
              </div>
              <div className="space-y-1">
                {ctx.categories.map((c) => (
                  <div key={c.id} className="flex items-center gap-2 text-sm">
                    <span className={`h-2.5 w-2.5 shrink-0 rounded-sm ${c.kind === 'used' ? CTX_COLORS[c.id] || 'bg-muted' : 'border border-line'}`} />
                    <span className={`flex-1 ${c.kind === 'used' ? '' : 'text-faint'}`}>{CTX_NAMES[c.id] || c.name}</span>
                    <span className="text-xs text-faint">{tokens(c.tokens)}</span>
                  </div>
                ))}
              </div>
              {caps.supports_compact !== false && <button
                disabled={busy}
                onClick={() => compactSession(sid).then((ok) => { if (ok) onClose() }).catch((e) => toast(e.message))}
                className="w-full rounded-lg border border-line px-4 py-2.5 text-sm hover:bg-surface2"
              >
                Сжать контекст (/compact)
                <span className="block text-[11px] text-faint">{engine === 'codex' ? 'Codex' : 'Claude'} перескажет разговор кратко и освободит место</span>
              </button>}
              {engine === 'codex' && <div className="text-xs text-faint">После сжатия размер контекста обновится со следующим ответом. История чата останется доступна.</div>}
            </div>
          )}
        </div>
    </Window>
  )
}
