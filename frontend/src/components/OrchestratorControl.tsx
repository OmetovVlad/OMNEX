import { useEffect, useId, useState } from 'react'
import { EFFORT_LABELS, EffortControl } from './ModelPicker'
import { api } from '../api'
import { setPrefs, setProjectOrchestrator, toast, useSessionAccountId, useStore } from '../store'
import { Network } from '../lib/icons'
import type { AccountInfo, AgentEngine, ModelInfo, Orchestrator, SessionView } from '../types'

const ENGINE_LABELS: Record<AgentEngine, string> = { claude: 'Claude', codex: 'Codex', api: 'API' }

/** Модели аккаунтов на время жизни страницы; неудачный запрос не запоминается. */
const loaded = new Map<string, ModelInfo[]>()
const loading = new Map<string, Promise<ModelInfo[]>>()
/** Номер последней смены исполнителя в чате: опоздавший ответ не затирает более новый выбор. */
const picks = new Map<string, number>()

function loadModels(account: string): Promise<ModelInfo[]> {
  let request = loading.get(account)
  if (!request) {
    request = api<ModelInfo[]>(`/api/delegation/models?account=${encodeURIComponent(account)}`)
      .then((models) => { loaded.set(account, models); return models })
      .catch((e) => { loading.delete(account); throw e })
    loading.set(account, request)
  }
  return request
}

/** account: null — список не нужен (берётся из чата). */
function useAccountModels(account: string | null) {
  const [failed, setFailed] = useState<{ account: string; text: string } | null>(null)
  const [, refresh] = useState(0)
  useEffect(() => {
    if (!account) return
    let live = true
    loadModels(account)
      .then(() => { if (live) { setFailed(null); refresh((n) => n + 1) } })
      .catch((e) => { if (live) setFailed({ account, text: e.message }) })
    return () => { live = false }
  }, [account])
  return {
    models: account ? loaded.get(account) : undefined,
    error: failed && failed.account === account ? failed.text : '',
  }
}

/** Какие модели аккаунта можно назначить исполнителю. */
function choicesFor(models: ModelInfo[], engine: AgentEngine, account?: AccountInfo): ModelInfo[] {
  return models.filter((m) => m.value !== 'default'
    && !(engine === 'claude' && m.value.startsWith('claude-'))
    && !(engine === 'api' && account?.only_manual_models && !m.manual))
}

const effortFor = (model: ModelInfo | undefined, ...preferred: (string | null)[]) =>
  preferred.find((level) => level && model?.supportedEffortLevels?.includes(level)) || null

/** Модель и размышление по умолчанию для исполнителей на этом движке. */
function workerFor(engine: AgentEngine, choices: ModelInfo[], current: string | null) {
  if (engine === 'claude') return { model: 'sonnet', effort: 'medium' }
  if (engine === 'api') return choices[0] ? { model: choices[0].value, effort: null } : null
  const model = choices.find((m) => m.value !== current && /fast/i.test(m.description || '')) || choices[1] || choices[0]
  return model ? { model: model.value, effort: effortFor(model, 'medium') } : null
}

function SwitchRow({ checked, label, hint, disabled, onChange }: {
  checked: boolean; label: string; hint: string; disabled?: boolean; onChange: (value: boolean) => void
}) {
  return (
    <button type="button" role="switch" aria-checked={checked} aria-label={label} disabled={disabled} onClick={() => onChange(!checked)}
      className="flex w-full items-center gap-3 py-1 text-left disabled:opacity-50">
      <span className="min-w-0 flex-1">
        <span className="block text-sm">{label}</span>
        <span className="block break-words text-[11px] leading-snug text-faint">{hint}</span>
      </span>
      <span className={`relative h-5 w-9 shrink-0 rounded-full transition-colors ${checked ? 'bg-accent' : 'bg-line'}`}>
        <span className={`absolute top-0.5 h-4 w-4 rounded-full bg-white shadow transition-all ${checked ? 'left-[18px]' : 'left-0.5'}`} />
      </span>
    </button>
  )
}

const FIELD = 'mt-1 block w-full min-w-0 truncate rounded-md border border-line bg-surface2 px-2 py-1.5 text-xs text-fg disabled:opacity-50'

/**
 * Режим оркестратора в окне выбора модели: модель чата ведёт работу, код пишут выбранные исполнители.
 * models и current — список и текущая модель самого чата.
 */
export function OrchestratorControl({ view, models, current }: { view: SessionView; models: ModelInfo[]; current: string | null }) {
  const project = useStore((s) => s.projects.find((item) => item.id === view.projectId))
  const accounts = useStore((s) => s.accounts)
  const defaults = useStore((s) => s.defaultAccount)
  const chatEngine = view.engine || 'claude'
  const chatAccount = useSessionAccountId(view.sid, chatEngine)
  const id = useId()
  const [pending, setPending] = useState<string | null>(null)

  const initial = (): Orchestrator => {
    if (chatEngine === 'api') return { on: false, engine: 'api', account: chatAccount, model: current || '', effort: null }
    const choices = choicesFor(models, chatEngine)
    return { on: false, engine: chatEngine, account: null, ...(workerFor(chatEngine, choices, current) || { model: '', effort: null }) }
  }
  const mode = view.prefs.orchestrator ?? initial()

  // «Аккаунт чата» — список уже есть; иначе это выбранный аккаунт или аккаунт движка по умолчанию
  const fromChat = mode.account === null && mode.engine === chatEngine
  const source = fromChat ? null : mode.account ?? defaults[mode.engine]
  const remote = useAccountModels(mode.on ? source : null)
  const list = fromChat ? models : remote.models
  const choices = choicesFor(list || [], mode.engine, accounts.find((a) => a.id === (mode.account ?? (fromChat ? chatAccount : source))))
  const levels = list?.find((m) => m.value === mode.model)?.supportedEffortLevels || []
  const save = (patch: Partial<Orchestrator>) => setPrefs(view.sid, { orchestrator: { ...mode, ...patch } })

  const key = `${mode.engine}|${mode.account ?? ''}`
  const options = [
    ...(chatEngine === 'api' ? [] : [{ value: `${chatEngine}|`, label: 'Аккаунт чата', disabled: false }]),
    ...accounts.map((a) => ({
      value: `${a.engine}|${a.id}`,
      label: `${ENGINE_LABELS[a.engine]} · ${a.name}${a.status === 'ok' ? '' : ' (нужен вход)'}`,
      disabled: a.status !== 'ok',
    })),
  ]
  if (!options.some((o) => o.value === key)) {
    options.unshift({ value: key, label: mode.account ? 'Аккаунт удалён' : `${ENGINE_LABELS[mode.engine]} · аккаунт по умолчанию`, disabled: false })
  }

  // Смена аккаунта сохраняется вместе с подходящей ему моделью: несогласованной пары не бывает
  const pickAccount = async (value: string) => {
    const [engine, rest] = value.split('|') as [AgentEngine, string]
    const account = rest || null
    const pick = (picks.get(view.sid) || 0) + 1
    picks.set(view.sid, pick)
    setPending(value)
    try {
      const own = account === null && engine === chatEngine
      const from = account ?? defaults[engine]
      if (!own && !from) throw new Error(`Нет аккаунта ${ENGINE_LABELS[engine]}`)
      const all = own ? models : await loadModels(from!)
      if (picks.get(view.sid) !== pick) return
      const next = workerFor(engine, choicesFor(all, engine, accounts.find((a) => a.id === from)), current)
      if (!next) throw new Error('У аккаунта нет моделей')
      const effort = engine === 'claude' ? effortFor(all.find((m) => m.value === next.model), mode.effort, next.effort) : next.effort
      const latest = useStore.getState().views[view.sid]?.prefs.orchestrator ?? mode
      setPrefs(view.sid, { orchestrator: { on: latest.on, engine, account, model: next.model, effort } })
    } catch (e) {
      toast((e as Error).message)
    } finally {
      if (picks.get(view.sid) === pick) setPending(null)
    }
  }

  const pickModel = (value: string) => {
    const model = choices.find((m) => m.value === value)
    save({ model: value, effort: effortFor(model, mode.effort, mode.engine === 'api' ? null : 'medium') })
  }

  const saved = project?.orchestrator
  const savedChatAccount = useSessionAccountId(view.sid, saved?.engine ?? chatEngine)
  const describe = (value: Orchestrator) => {
    const account = accounts.find((a) => a.id === value.account)
    const foreign = value.account ? value.engine !== chatEngine || value.account !== savedChatAccount : value.engine !== chatEngine
    return [
      foreign && `${ENGINE_LABELS[value.engine]} · ${value.account ? account?.name || 'аккаунт удалён' : 'аккаунт по умолчанию'}`,
      [...(loaded.get(value.account || '') || []), ...models].find((m) => m.value === value.model)?.displayName || value.model,
      value.effort && `размышление: ${(EFFORT_LABELS[value.effort] || value.effort).toLowerCase()}`,
    ].filter(Boolean).join(', ')
  }

  return (
    <div className="border-t border-line/60 px-3 pt-2 pb-3">
      <div className="caption mb-1 flex items-center gap-1.5 px-0"><Network size={12} /> Оркестратор</div>
      <SwitchRow checked={mode.on} label="Режим оркестратора" disabled={!!pending} onChange={(on) => save({ on })}
        hint="Модель чата ставит задачи и проверяет, код пишут исполнители" />
      {mode.on && (
        <>
          <div className="mt-2 text-[12px] text-muted">
            <label htmlFor={`${id}-account`}>Кто исполняет</label>
            <select id={`${id}-account`} value={pending ?? key} disabled={!!pending} onChange={(e) => pickAccount(e.target.value)} className={FIELD}>
              {options.map((o) => <option key={o.value} value={o.value} disabled={o.disabled && o.value !== key}>{o.label}</option>)}
            </select>
          </div>
          {pending || (!list && !remote.error && source) ? <div className="mt-2 text-xs text-faint">Загружаю модели…</div>
            : remote.error ? <div role="alert" className="mt-2 break-words text-xs text-bad">{remote.error}</div>
            : !choices.length ? <div className="mt-2 text-xs text-faint">У аккаунта нет моделей</div>
            : (
              <>
                <div className="mt-2 mb-1.5 text-[12px] text-muted">Модель исполнителей</div>
                {choices.length <= 4 ? (
                  <div role="radiogroup" aria-label="Модель исполнителей" className="flex gap-0.5 rounded-[calc(10px*var(--radius-scale,1))] border border-line/70 bg-bg p-[3px]">
                    {choices.map((m) => {
                      const on = m.value === mode.model
                      return (
                        <button key={m.value} type="button" role="radio" aria-checked={on} title={m.displayName} onClick={() => pickModel(m.value)}
                          className={`h-7 min-w-0 flex-1 truncate rounded-[calc(7px*var(--radius-scale,1))] px-1 text-xs ${on ? 'bg-surface2 text-fg shadow-[0_1px_2px_rgba(0,0,0,0.25)] ring-1 ring-line' : 'text-faint hover:text-fg'}`}>
                          {mode.engine === 'claude' ? m.displayName.split(' ')[0] : m.displayName}
                        </button>
                      )
                    })}
                  </div>
                ) : (
                  <select aria-label="Модель исполнителей" value={mode.model} onChange={(e) => pickModel(e.target.value)} className={FIELD}>
                    {!choices.some((m) => m.value === mode.model) && <option value={mode.model}>{mode.model}</option>}
                    {choices.map((m) => <option key={m.value} value={m.value}>{m.displayName}</option>)}
                  </select>
                )}
                {levels.length > 0 && <EffortControl bare title="Размышление исполнителей" levels={levels} effort={mode.effort} codex={mode.engine === 'codex'} running={view.state.running}
                  onChange={(level) => save({ effort: level === 'default' ? null : level })} />}
              </>
            )}
        </>
      )}
      {project && (mode.on || saved) && (
        <div className="mt-2 border-t border-line/60 pt-1.5">
          <SwitchRow checked={!!saved} label="Включать в новых чатах" disabled={!!pending} onChange={(on) => {
            setProjectOrchestrator(project.id, on ? mode : null).catch((e) => toast(e.message))
          }} hint={`Проект «${project.name}»${saved ? ` · ${describe(saved)}` : ''}`} />
        </div>
      )}
    </div>
  )
}
