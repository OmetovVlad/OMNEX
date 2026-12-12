import { useMemo, useState } from 'react'
import { ChevronRight, FolderOpen, GitBranch, Pencil, Play, Plus, Workflow } from '../../lib/icons'
import { baseName, when } from '../../lib/format'
import { openScenarios, toast } from '../../store'
import { createScenario, isActive, needsUser, setScenarioEnabled, startScenario, useScenarios } from '../../scenarios/store'
import type { RunSummary, Scenario } from '../../scenarios/types'
import { Window, WindowBody } from '../Window'
import { Field, RunStatusPill, Toggle } from './ui'
import { ago, btn, chip, input, primary, triggerText, usesLinear } from '../../scenarios/labels'

type Tab = 'user' | 'active' | 'done'


function StartDialog({ scenario, onClose }: { scenario: Scenario; onClose: () => void }) {
  const linear = usesLinear(scenario)
  const [issue, setIssue] = useState('')
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const ready = linear ? !!issue.trim() || !!text.trim() : !!text.trim()
  const start = async () => {
    setBusy(true)
    try {
      const run = await startScenario(scenario.id, { ...(issue.trim() ? { issue: issue.trim().toUpperCase() } : {}), ...(text.trim() ? { text: text.trim() } : {}) })
      onClose()
      openScenarios({ view: 'run', id: run })
    } catch (e: any) {
      toast(e.message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <Window id="scenario-start" title="Запустить сценарий" subtitle={scenario.name} size={{ w: 520, h: 460 }} mobile="sheet" onClose={onClose}>
      <WindowBody className="space-y-4 pt-4">
        {linear && (
          <Field title="Задача Linear" hint="Номер задачи, например SL-123. Сценарий прочитает описание и комментарии сам.">
            <input autoFocus className={`${input} font-mono uppercase`} placeholder="SL-123" value={issue} onChange={(e) => setIssue(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && ready && !busy && start()} />
          </Field>
        )}
        <Field title={linear ? 'Или текст задачи' : 'Что сделать'} hint={linear ? 'Если задачи в Linear нет — опишите её здесь.' : 'Текст задачи попадёт в промпты как {{input.text}}.'}>
          <textarea autoFocus={!linear} rows={6} className={`${input} resize-y leading-relaxed`} value={text} onChange={(e) => setText(e.target.value)}
            placeholder="Например: на странице профиля кнопка «Сохранить» не блокируется во время отправки формы." />
        </Field>
        <div className="rounded-lg bg-surface2/60 px-3 py-2 text-xs text-muted">
          Прогон выполняет сервер OMNEX на ПК: браузер можно закрыть. Когда понадобится ваше решение, прогон появится во вкладке «Ждут вас».
        </div>
      </WindowBody>
      <div className="safe-bottom flex shrink-0 justify-end gap-2 border-t border-line/60 px-5 py-3">
        <button className={btn} onClick={onClose}>Отмена</button>
        <button className={primary} disabled={!ready || busy} onClick={start}><Play size={14} /> {busy ? 'Запуск…' : 'Запустить'}</button>
      </div>
    </Window>
  )
}

export function TemplateDialog({ onClose }: { onClose: () => void }) {
  const templates = useScenarios((s) => s.templates)
  const [busy, setBusy] = useState<string | null>(null)
  const create = async (template: string | null) => {
    setBusy(template || 'blank')
    try {
      const s = await createScenario(template ? { template } : {
        scenario: {
          name: 'Новый сценарий', description: '', enabled: false, trigger: null, stand: null, steps: [],
          project: { cwd: '', base_branch: 'main', remote: 'origin', protected_branches: ['main', 'master', 'prod'], workspace: { copy_files: [], link_dirs: [], install: '', env: {} } },
          limits: { max_parallel: 1, max_queue: 10 }, agent_defaults: { account: null, model: 'sonnet', effort: 'high' },
        },
      })
      onClose()
      openScenarios({ view: 'edit', id: s.id })
    } catch (e: any) {
      toast(e.message)
    } finally {
      setBusy(null)
    }
  }
  return (
    <Window id="scenario-template" title="Новый сценарий" subtitle="Начните с шаблона — его можно изменить" size={{ w: 560, h: 520 }} mobile="sheet" onClose={onClose}>
      <WindowBody className="space-y-2 pt-4">
        {templates.map((t) => (
          <button key={t.id} disabled={!!busy} onClick={() => create(t.id)}
            className="flex w-full items-start gap-3 rounded-xl border border-line bg-surface px-3.5 py-3 text-left hover:border-faint/60 hover:bg-surface2 disabled:opacity-60">
            <Workflow size={18} className="mt-0.5 shrink-0 text-accent" />
            <span className="min-w-0 flex-1">
              <span className="block text-sm font-medium">{t.name}</span>
              <span className="mt-0.5 block text-xs leading-relaxed text-muted">{t.description}</span>
            </span>
            {busy === t.id ? <span className="spin-star text-accent">✻</span> : <ChevronRight size={15} className="mt-0.5 shrink-0 text-faint" />}
          </button>
        ))}
        <button disabled={!!busy} onClick={() => create(null)}
          className="flex w-full items-center gap-3 rounded-xl border border-dashed border-line px-3.5 py-3 text-left text-sm text-muted hover:border-faint hover:text-fg disabled:opacity-60">
          <Plus size={16} className="shrink-0" /> Пустой сценарий
        </button>
      </WindowBody>
    </Window>
  )
}

function ScenarioCard({ scenario, runs, onStart }: { scenario: Scenario; runs: RunSummary[]; onStart: () => void }) {
  const active = Math.max(runs.filter(isActive).length, scenario.status?.active ?? 0)
  const waiting = Math.max(runs.filter(needsUser).length, scenario.status?.waiting ?? 0)
  const running = runs.some((r) => r.status === 'running')
  return (
    <div className={`rounded-xl border bg-surface ${scenario.enabled ? 'border-line' : 'border-line/60'}`}>
      <div className="flex items-start gap-3 p-4">
        <Workflow size={18} className={`mt-0.5 shrink-0 ${scenario.enabled ? 'text-accent' : 'text-faint'}`} />
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <span className="truncate font-medium">{scenario.name}</span>
            {running && <span className="spin-star shrink-0 text-xs text-accent" title="Прогон идёт">✻</span>}
          </div>
          {scenario.description && <div className="mt-0.5 line-clamp-2 text-sm text-muted">{scenario.description}</div>}
          <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-faint">
            <span className="flex items-center gap-1"><FolderOpen size={11} /> {scenario.project.cwd ? baseName(scenario.project.cwd) : 'проект не выбран'}</span>
            {scenario.project.base_branch && <span className="flex items-center gap-1"><GitBranch size={11} /> от {scenario.project.base_branch}</span>}
            <span>{scenario.steps.length} шагов</span>
          </div>
          <div className="mt-1 text-xs text-muted">{triggerText(scenario)}</div>
          {scenario.trigger && scenario.enabled && scenario.status?.next_poll && !scenario.status.error && (
            <div className="mt-0.5 text-[11px] text-faint">
              следующая проверка: {when(scenario.status.next_poll)}{scenario.status.last_poll ? ` · прошлая ${ago(scenario.status.last_poll)}` : ''}
            </div>
          )}
          {scenario.trigger && scenario.status?.error && (
            <div className="mt-1 rounded-md border border-bad/30 bg-bad/5 px-2 py-1 text-[11px] text-bad">Опрос Linear: {scenario.status.error}</div>
          )}
          {(active > 0 || waiting > 0) && (
            <div className="mt-1.5 flex flex-wrap gap-1.5 text-[11px]">
              {active > 0 && <span className="rounded-full border border-line px-2 py-px text-muted">активных: {active}</span>}
              {waiting > 0 && <span className="rounded-full border border-warn/50 bg-warn/10 px-2 py-px text-warn">ждут вас: {waiting}</span>}
            </div>
          )}
        </div>
        {scenario.trigger && (
          <div className="flex flex-col items-end gap-1">
            <Toggle on={scenario.enabled} label={scenario.enabled ? 'Автозапуск включён' : 'Автозапуск выключен'}
              onChange={(v) => setScenarioEnabled(scenario, v).catch((e) => toast(e.message))} />
            <span className="text-[10px] text-faint">{scenario.enabled ? 'авто' : 'выкл'}</span>
          </div>
        )}
      </div>
      <div className="flex items-center gap-1 border-t border-line/60 px-2 py-1.5">
        <button onClick={onStart} disabled={!scenario.project.cwd || !scenario.steps.length}
          title={!scenario.project.cwd ? 'Сначала выберите проект' : !scenario.steps.length ? 'В сценарии нет шагов' : 'Запустить вручную'}
          className="flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs text-fg hover:bg-surface2 disabled:opacity-40">
          <Play size={13} className="text-accent" /> Запустить
        </button>
        <button onClick={() => openScenarios({ view: 'edit', id: scenario.id })} className="flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs text-muted hover:bg-surface2">
          <Pencil size={13} /> Изменить
        </button>
      </div>
    </div>
  )
}

export function RunRow({ run }: { run: RunSummary }) {
  const user = needsUser(run)
  const current = run.steps.find((s) => s.step === run.current)?.title || run.steps.at(-1)?.title
  return (
    <button onClick={() => openScenarios({ view: 'run', id: run.id })}
      className={`block w-full rounded-xl border px-3.5 py-2.5 text-left hover:bg-surface2/60 ${user ? 'border-warn/50 bg-warn/5' : 'border-line bg-surface'}`}>
      <div className="flex items-center gap-2">
        {run.issue && <span className="shrink-0 font-mono text-xs text-muted">{run.issue.identifier}</span>}
        <span className="min-w-0 flex-1 truncate text-sm font-medium">{run.issue ? run.issue.title : run.title}</span>
        <RunStatusPill run={run} />
      </div>
      <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-xs text-faint">
        <span className="truncate">{run.scenario_name}</span>
        {user && run.wait ? <span className="text-warn">{run.wait.title}</span> : current && <span className="truncate text-muted">{current}</span>}
        <span className="ml-auto shrink-0">{ago(run.updated || run.created)}</span>
      </div>
    </button>
  )
}

export function ScenarioList() {
  const scenarios = useScenarios((s) => s.scenarios)
  const runs = useScenarios((s) => s.runs)
  const loaded = useScenarios((s) => s.loaded)
  const error = useScenarios((s) => s.error)
  const [start, setStart] = useState<Scenario | null>(null)
  const [templates, setTemplates] = useState(false)
  const groups = useMemo(() => ({
    user: runs.filter(needsUser),
    active: runs.filter((r) => isActive(r) && !needsUser(r)),
    done: runs.filter((r) => !isActive(r)),
  }), [runs])
  const [tab, setTab] = useState<Tab | null>(null)
  const shown: Tab = tab ?? (groups.user.length ? 'user' : groups.active.length ? 'active' : 'done')
  const tabs: [Tab, string][] = [['user', 'Ждут вас'], ['active', 'Идут'], ['done', 'Завершённые']]

  if (!loaded) return <div className="flex flex-1 items-center justify-center py-20 text-3xl text-accent"><span className="spin-star">✻</span></div>

  return (
    <div className="mx-auto layout-content space-y-6 px-4 py-6 max-md:pb-[calc(1.5rem+var(--sab))] md:px-6">
      {error && <div className="rounded-xl border border-bad/40 bg-bad/5 px-3.5 py-2.5 text-sm text-bad">{error}</div>}
      {runs.length > 0 && (
        <section>
          <div className="mb-2 flex flex-wrap gap-1.5" role="tablist" aria-label="Прогоны">
            {tabs.map(([t, l]) => (
              <button key={t} role="tab" aria-selected={shown === t} onClick={() => setTab(t)} className={chip(shown === t)}>
                {l} <span className={t === 'user' && groups.user.length ? 'text-warn' : 'text-faint'}>{groups[t].length}</span>
              </button>
            ))}
          </div>
          <div className="space-y-1.5">
            {groups[shown].length === 0
              ? <div className="rounded-xl border border-dashed border-line px-4 py-6 text-center text-sm text-faint">
                  {shown === 'user' ? 'Ничего не ждёт вашего решения' : shown === 'active' ? 'Сейчас ничего не выполняется' : 'Завершённых прогонов пока нет'}
                </div>
              : groups[shown].slice(0, shown === 'done' ? 50 : undefined).map((r) => <RunRow key={r.id} run={r} />)}
          </div>
        </section>
      )}
      <section className="space-y-3">
        <div className="caption !px-0.5">Сценарии</div>
        {scenarios.length === 0 ? (
          <div className="flex flex-col items-center py-12 text-center">
            <Workflow size={40} className="mb-3 text-accent" />
            <div className="text-lg font-medium">Пока нет сценариев</div>
            <div className="mt-1 max-w-md text-sm text-muted">
              Сценарий ведёт задачу от постановки до выкладки: агенты пишут код, проверяют его друг за другом, а вы только подтверждаете результат.
            </div>
            <button onClick={() => setTemplates(true)} className="mt-5 flex items-center gap-2 rounded-xl bg-accent px-5 py-2.5 font-medium text-on-accent hover:bg-accent-hi">
              <Plus size={17} /> Создать из шаблона
            </button>
          </div>
        ) : scenarios.map((s) => <ScenarioCard key={s.id} scenario={s} runs={runs.filter((r) => r.scenario === s.id)} onStart={() => setStart(s)} />)}
      </section>
      {start && <StartDialog scenario={start} onClose={() => setStart(null)} />}
      {templates && <TemplateDialog onClose={() => setTemplates(false)} />}
    </div>
  )
}
