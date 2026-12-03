import { AlertTriangle, FolderOpen, Trash2, User } from 'lucide-react'
import { Window } from './Window'
import { useState } from 'react'
import { Select } from './Dropdown'
import { baseName } from '../lib/format'
import { agentSlug, deleteAgentDef, saveAgentDef, type AgentDef } from '../lib/agent-defs'
import { toast, invalidateCaps } from '../store'
import type { Engine } from '../types'

const CLAUDE_TEMPLATE = `Ты — специалист по …

Когда тебя вызывают:
1. …
2. …

Правила:
- …

В конце верни краткий итог: что сделано и что осталось.
`

const CODEX_TEMPLATE = `Ты — субагент для …

- Работай только в рамках поручения.
- …

В конце верни краткий итог: что сделано и что осталось.
`

const input = 'w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm outline-none placeholder:text-faint focus:border-faint'
const label = 'mb-1 block text-xs font-medium text-muted'
const hint = 'mt-1 text-[11px] text-faint'

const CLAUDE_MODELS = ['inherit', 'sonnet', 'opus', 'haiku', 'fable']
const CLAUDE_EFFORT = ['low', 'medium', 'high', 'xhigh', 'max']
const CODEX_EFFORT = ['minimal', 'low', 'medium', 'high', 'xhigh']
const PERMISSION_MODES: [string, string][] = [
  ['default', 'Спрашивать (default)'], ['acceptEdits', 'Принимать правки (acceptEdits)'], ['plan', 'Только план (plan)'],
  ['auto', 'Авто (auto)'], ['dontAsk', 'Не спрашивать (dontAsk)'], ['bypassPermissions', 'Без проверок (bypassPermissions)'],
]
const SANDBOX: [string, string][] = [
  ['read-only', 'Только чтение (read-only)'], ['workspace-write', 'Запись в папке проекта (workspace-write)'],
  ['danger-full-access', 'Полный доступ (danger-full-access)'],
]

const str = (v: unknown) => (typeof v === 'string' ? v : Array.isArray(v) ? v.join(', ') : '')

/** Создание и правка определения агента: субагент Claude Code или роль субагента Codex. */
export function AgentEditor({ agent, cwd: initialCwd, projects = [], engine, onClose, onSaved }: {
  engine: Engine
  agent: AgentDef | null
  cwd: string | null
  projects?: string[]
  onClose: () => void
  onSaved: () => void
}) {
  const codex = engine === 'codex'
  const f = agent?.fields || {}
  const [cwd, setCwd] = useState<string | null>(initialCwd || projects[0] || null)
  const [scope, setScope] = useState<'user' | 'project'>(agent?.scope || 'user')
  const [name, setName] = useState(agent?.name || '')
  const [nameTouched, setNameTouched] = useState(!!agent)
  const [title, setTitle] = useState('')
  const [description, setDescription] = useState(agent?.description || '')
  const [prompt, setPrompt] = useState(agent?.prompt || (agent ? '' : codex ? CODEX_TEMPLATE : CLAUDE_TEMPLATE))
  const [model, setModel] = useState(str(f.model))
  const [effort, setEffort] = useState(str(codex ? f.model_reasoning_effort : f.effort))
  const [mode, setMode] = useState(str(f.permissionMode))
  const [tools, setTools] = useState(str(f.tools))
  const [background, setBackground] = useState(f.background === true)
  const [sandbox, setSandbox] = useState(str(f.sandbox_mode))
  const [nicknames, setNicknames] = useState(str(f.nickname_candidates))
  const [busy, setBusy] = useState(false)
  const shown = codex ? name : `@agent-${name}`
  const agentName = codex ? 'Codex' : 'Claude'

  const fields = (): Record<string, string | boolean | string[]> => codex
    ? {
        model: model.trim(), model_reasoning_effort: effort, sandbox_mode: sandbox,
        nickname_candidates: nicknames.split(',').map((x) => x.trim()).filter(Boolean),
      }
    : { model: model.trim(), effort, permissionMode: mode, tools: tools.trim(), background }

  const save = async () => {
    setBusy(true)
    try {
      const res = await saveAgentDef({
        engine, scope, cwd: scope === 'project' ? cwd : null, name, description, prompt, fields: fields(), original: agent?.name,
      })
      toast(agent ? 'Агент сохранён' : `Агент ${codex ? res.name : '@agent-' + res.name} создан`)
      for (const w of res.warnings || []) toast(w)
      invalidateCaps()
      onSaved()
    } catch (e: any) {
      toast(e.message)
    } finally {
      setBusy(false)
    }
  }

  const remove = async () => {
    if (!agent || !confirm(`Удалить агента ${agent.name}?`)) return
    try {
      await deleteAgentDef(engine, agent.scope, agent.name, agent.scope === 'project' ? cwd : null)
      toast('Агент удалён')
      invalidateCaps()
      onSaved()
    } catch (e: any) {
      toast(e.message)
    }
  }

  return (
    <Window id="agent-editor" title={agent ? `${codex ? 'Роль' : 'Агент'} ${agent.name}` : codex ? 'Новая роль субагента Codex' : 'Новый субагент Claude'} size={{ w: 680, h: 720 }} min={{ w: 420, h: 360 }} onClose={onClose}
      actions={<>{agent && (
            <button title="Удалить" onClick={remove} aria-label="Удалить" className="window-btn hover:!bg-bad/10 hover:!text-bad"><Trash2 size={14} /></button>
          )}</>}>

        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-4 py-4">
          {agent?.error && (
            <div className="flex gap-2 rounded-lg border border-warn/40 bg-warn/10 px-3 py-2 text-xs text-warn"><AlertTriangle size={14} className="mt-0.5 shrink-0" /> {agent.error}</div>
          )}
          {codex && scope === 'project' && agent?.trusted === false && (
            <div className="flex gap-2 rounded-lg border border-warn/40 bg-warn/10 px-3 py-2 text-xs text-warn">
              <AlertTriangle size={14} className="mt-0.5 shrink-0" /> Проект не отмечен доверенным в Codex — роли из .codex/agents он не загрузит, пока проекту не дадут доверие.
            </div>
          )}

          {!agent && (
            <div className="grid grid-cols-2 gap-2">
              {([['user', User, 'Личный', 'во всех проектах'], ['project', FolderOpen, 'Этого проекта', cwd ? baseName(cwd) : 'нет проекта']] as const).map(([v, Icon, l, h]) => (
                <button
                  key={v}
                  disabled={v === 'project' && !cwd}
                  onClick={() => setScope(v)}
                  className={`rounded-xl border px-3 py-2.5 text-left disabled:opacity-40 ${scope === v ? 'border-accent bg-accent/10' : 'border-line hover:border-faint'}`}
                >
                  <div className="flex items-center gap-1.5 text-sm font-medium"><Icon size={14} className="text-accent" /> {l}</div>
                  <div className="mt-0.5 truncate text-[11px] text-faint">{h}</div>
                </button>
              ))}
            </div>
          )}

          {!agent && scope === 'project' && projects.length > 0 && (
            <div>
              <label className={label}>Проект</label>
              <Select className={input} title="Проект" value={cwd || ''} onChange={setCwd}
                options={projects.map((p) => ({ value: p, label: baseName(p), hint: p }))} />
            </div>
          )}
          {!agent && scope === 'project' && codex && (
            <div className={hint}>Codex читает роли проекта (.codex/agents) только в доверенном проекте.</div>
          )}

          {!agent && (
            <div>
              <label className={label}>Название</label>
              <input
                className={input}
                placeholder="Например: Ревьюер кода"
                value={title}
                onChange={(e) => {
                  setTitle(e.target.value)
                  if (!nameTouched) setName(agentSlug(e.target.value))
                }}
              />
            </div>
          )}

          <div>
            <label className={label}>Имя</label>
            <div className="flex items-center rounded-lg border border-line bg-bg focus-within:border-faint">
              {!codex && <span className="pl-3 font-mono text-sm text-faint">@agent-</span>}
              <input
                className={`w-full bg-transparent py-2 font-mono text-sm outline-none placeholder:text-faint ${codex ? 'px-3' : 'px-0.5'}`}
                placeholder={codex ? 'reviewer' : 'code-reviewer'}
                value={name}
                onChange={(e) => {
                  setNameTouched(true)
                  setName(e.target.value.toLowerCase().replace(codex ? /[^a-z0-9_-]/g : /[^a-z0-9-]/g, ''))
                }}
              />
            </div>
            <div className={hint}>
              {codex ? 'латиница, цифры, дефис и _ — по этому имени Codex выбирает роль (agent_type) при запуске субагента'
                : 'латиница, цифры и дефис — по имени «@agent-имя» Claude вызывает этого субагента'}
            </div>
          </div>

          <div>
            <label className={label}>Когда поручать</label>
            <textarea
              rows={3}
              className={`${input} resize-y leading-relaxed`}
              placeholder={codex ? 'Ревью изменений: ищет ошибки, риски и недостающие тесты. Код не меняет.' : 'Используй после любых правок кода: проверяет качество, безопасность и тесты.'}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
            <div className={hint}>По описанию {agentName} решает, когда отдать задачу этому {codex ? 'субагенту' : 'агенту'}.</div>
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <label className={label}>Модель</label>
              <input className={input} list={`agent-models-${engine}`} placeholder={codex ? 'как у основного агента' : 'по умолчанию'} value={model} onChange={(e) => setModel(e.target.value)} />
              {!codex && <datalist id="agent-models-claude">{CLAUDE_MODELS.map((m) => <option key={m} value={m} />)}</datalist>}
              <div className={hint}>{codex ? 'например gpt-5.5; пусто — модель основного чата' : 'sonnet, opus, haiku, inherit или полный id'}</div>
            </div>
            <div>
              <label className={label}>Усилие (effort)</label>
              <Select className={input} title="Усилие" value={effort} onChange={setEffort}
                options={[{ value: '', label: 'По умолчанию' }, ...(codex ? CODEX_EFFORT : CLAUDE_EFFORT).map((v) => ({ value: v, label: v }))]} />
            </div>
          </div>

          {codex ? (
            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <label className={label}>Песочница</label>
                <Select className={input} title="Песочница" value={sandbox} onChange={setSandbox}
                  options={[{ value: '', label: 'Как у основного агента' }, ...SANDBOX.map(([value, l]) => ({ value, label: l }))]} />
              </div>
              <div>
                <label className={label}>Никнеймы</label>
                <input className={input} placeholder="Ann, Bob" value={nicknames} onChange={(e) => setNicknames(e.target.value)} />
                <div className={hint}>через запятую, латиница — так Codex подписывает запущенных субагентов</div>
              </div>
            </div>
          ) : (
            <>
              <div className="grid gap-3 sm:grid-cols-2">
                <div>
                  <label className={label}>Режим разрешений</label>
                  <Select className={input} title="Режим разрешений" value={mode} onChange={setMode}
                    options={[{ value: '', label: 'Как у основного чата' }, ...PERMISSION_MODES.map(([value, l]) => ({ value, label: l }))]} />
                </div>
                <div>
                  <label className={label}>Инструменты</label>
                  <input className={`${input} font-mono`} placeholder="все инструменты" value={tools} onChange={(e) => setTools(e.target.value)} />
                  <div className={hint}>через запятую: Read, Grep, Glob, Bash…</div>
                </div>
              </div>
              <label className="flex cursor-pointer items-start gap-2 text-sm">
                <input type="checkbox" className="mt-0.5 h-4 w-4 shrink-0 accent-accent" checked={background} onChange={(e) => setBackground(e.target.checked)} />
                <span>
                  Фоновый агент
                  <span className="block text-[11px] text-faint">работает в фоне, пока основной чат продолжает отвечать</span>
                </span>
              </label>
            </>
          )}

          <div className="flex min-h-[240px] flex-col">
            <label className={label}>{codex ? 'Инструкции роли (developer_instructions)' : 'Системный промпт агента (Markdown)'}</label>
            <textarea
              className={`${input} min-h-[240px] flex-1 resize-y font-mono text-[13px] leading-relaxed`}
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
            />
          </div>

          {agent?.extra?.length ? (
            <div className="text-[11px] text-faint">Прочие поля сохранятся без изменений: {agent.extra.join(', ')}.</div>
          ) : null}
          {agent && <div className="break-all font-mono text-[11px] text-faint">{agent.path}</div>}
          {!agent && <div className="text-[11px] text-faint">Вызов: {shown || '…'}</div>}
        </div>

        <div className="flex shrink-0 justify-end gap-2 border-t border-line/60 px-4 py-3 safe-bottom">
          <button className="rounded-lg px-4 py-2 text-sm text-muted hover:bg-surface2" onClick={onClose}>Отмена</button>
          <button
            disabled={busy || !name || !description.trim() || !prompt.trim() || (scope === 'project' && !cwd)}
            onClick={save}
            className="rounded-lg bg-accent px-4 py-2 text-sm font-medium text-on-accent hover:bg-accent-hi disabled:opacity-40"
          >
            {busy ? 'Сохранение…' : agent ? 'Сохранить' : codex ? 'Создать роль' : 'Создать агента'}
          </button>
        </div>
    </Window>
  )
}
