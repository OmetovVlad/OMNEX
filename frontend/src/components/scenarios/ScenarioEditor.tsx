import { useEffect, useMemo, useState } from 'react'
import { Braces, Plus, Save, Trash2, Workflow } from '../../lib/icons'
import { api } from '../../api'
import { Select } from '../Dropdown'
import { Window, WindowBody } from '../Window'
import { openScenarios, toast, useStore } from '../../store'
import { baseName, foldPath } from '../../lib/format'
import { deleteScenario, saveScenario, useScenarios } from '../../scenarios/store'
import type { LinearInfo, LinearTeam, LinearTrigger, Scenario, Stand, Step, StepType } from '../../scenarios/types'
import { PageHeader } from './RunView'
import { StepEditor } from './StepEditor'
import { EnvField, Field, LinesField, Section, Toggle } from './ui'
import { btn, chip, input, newStep, primary, STEP_TYPES } from '../../scenarios/labels'

const DAYS = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс']
const EFFORTS = ['low', 'medium', 'high', 'xhigh', 'max']
const STAND: Stand = { command: 'npm run start', port: 3000, url: 'http://localhost:3000', env: { BROWSER: 'none', PORT: '3000' }, startup_timeout: 300 }
const TRIGGER: LinearTrigger = { kind: 'linear_issues', team: '', states: [], labels: [], assignee: 'me', interval: 5, hours: null }

const num = (v: string, fallback: number) => (Number.isFinite(+v) && v !== '' ? +v : fallback)

function useLinear(team: string | undefined, active: boolean) {
  const [info, setInfo] = useState<LinearInfo | null>(null)
  const [loaded, setLoaded] = useState<{ team: string; meta: LinearTeam | null } | null>(null)
  useEffect(() => {
    if (!active || info) return
    api<LinearInfo>('/api/scenarios/linear').then(setInfo).catch((e) => setInfo({ ok: false, error: e.message }))
  }, [active, info])
  useEffect(() => {
    if (!active || !team) return
    let alive = true
    api<LinearTeam>(`/api/scenarios/linear/team?key=${encodeURIComponent(team)}`)
      .then((meta) => alive && setLoaded({ team, meta }))
      .catch(() => alive && setLoaded({ team, meta: null }))
    return () => { alive = false }
  }, [active, team])
  return { info, meta: active && team && loaded?.team === team ? loaded.meta : null }
}

function MultiChips({ options, value, onChange, empty }: { options: string[]; value: string[]; onChange: (v: string[]) => void; empty: string }) {
  const all = [...new Set([...options, ...value])]
  if (!all.length) return <div className="text-xs text-faint">{empty}</div>
  return (
    <div className="flex flex-wrap gap-1.5">
      {all.map((o) => {
        const on = value.includes(o)
        return <button key={o} type="button" className={chip(on)} onClick={() => onChange(on ? value.filter((x) => x !== o) : [...value, o])}>{o}</button>
      })}
    </div>
  )
}

function TriggerEditor({ value, onChange, linear }: { value: LinearTrigger | null; onChange: (t: LinearTrigger | null) => void; linear: ReturnType<typeof useLinear> }) {
  const { info, meta } = linear
  const t = value
  const up = (patch: Partial<LinearTrigger>) => t && onChange({ ...t, ...patch })
  return (
    <>
      <div className="flex flex-wrap gap-1.5">
        {([[null, 'Только вручную'], ['linear_issues', 'Задачи Linear'], ['linear_comments', 'Комментарии Linear']] as const).map(([k, l]) => (
          <button key={String(k)} type="button" className={chip((t?.kind ?? null) === k)}
            onClick={() => onChange(k ? { ...(t || TRIGGER), kind: k } : null)}>{l}</button>
        ))}
      </div>
      {t && (
        <>
          {info && !info.ok && (
            <div className="rounded-lg border border-warn/40 bg-warn/5 px-3 py-2 text-xs text-warn">
              Linear недоступен: {info.error || 'нет ключа'}. Установите аддон Linear в Маркетплейсе и укажите ключ — сценарий возьмёт его оттуда.
            </div>
          )}
          {info?.ok && info.viewer?.name && <div className="text-xs text-faint">Linear: вы — {info.viewer.name}</div>}
          <div className="grid gap-3 sm:grid-cols-2">
            <Field title="Команда">
              {info?.teams?.length
                ? <Select className={input} title="Команда Linear" value={t.team} onChange={(team) => up({ team, states: team === t.team ? t.states : [], labels: team === t.team ? t.labels : [] })}
                    options={info.teams.map((x) => ({ value: x.key, label: `${x.key} · ${x.name}` }))} />
                : <input className={`${input} font-mono uppercase`} placeholder="SL" value={t.team} onChange={(e) => up({ team: e.target.value.toUpperCase() })} />}
            </Field>
            <Field title="Чьи задачи">
              <div className="flex gap-1.5">
                <button type="button" className={chip(t.assignee === 'me')} onClick={() => up({ assignee: 'me' })}>Назначенные на меня</button>
                <button type="button" className={chip(t.assignee === 'any')} onClick={() => up({ assignee: 'any' })}>Все</button>
              </div>
            </Field>
          </div>
          {t.kind === 'linear_issues' && (
            <Field title="Статусы" hint="Задача в одном из этих статусов запускает прогон. Повторно — только после смены статуса.">
              <MultiChips options={meta?.states.map((s) => s.name) || []} value={t.states} onChange={(states) => up({ states })} empty="Выберите команду, чтобы увидеть статусы" />
            </Field>
          )}
          <Field title="Метки" hint="Пусто — любые. Иначе нужна хотя бы одна из выбранных.">
            <MultiChips options={meta?.labels || []} value={t.labels} onChange={(labels) => up({ labels })} empty="Меток нет или команда не выбрана" />
          </Field>
          <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
            <label className="flex items-center gap-2 whitespace-nowrap text-sm text-muted">Проверять каждые
              <input type="number" min={1} max={60} className={`${input} w-20`} value={t.interval} onChange={(e) => up({ interval: num(e.target.value, 5) })} /> мин
            </label>
            <label className="flex items-center gap-2 text-sm text-muted">
              <Toggle on={!!t.hours} onChange={(on) => up({ hours: on ? { days: [0, 1, 2, 3, 4], from: '09:00', to: '20:00' } : null })} /> Только в рабочие часы
            </label>
          </div>
          {t.hours && (
            <div className="flex flex-wrap items-center gap-3">
              <div className="flex gap-1">
                {DAYS.map((d, i) => {
                  const on = t.hours!.days.includes(i)
                  return <button key={d} type="button" className={`h-8 w-9 rounded-md text-xs ${on ? 'bg-accent text-on-accent' : 'bg-surface2 text-muted'}`}
                    onClick={() => up({ hours: { ...t.hours!, days: on ? t.hours!.days.filter((x) => x !== i) : [...t.hours!.days, i].sort() } })}>{d}</button>
                })}
              </div>
              <input type="time" className={`${input} w-28`} value={t.hours.from} onChange={(e) => up({ hours: { ...t.hours!, from: e.target.value } })} />
              <span className="text-muted">—</span>
              <input type="time" className={`${input} w-28`} value={t.hours.to} onChange={(e) => up({ hours: { ...t.hours!, to: e.target.value } })} />
            </div>
          )}
        </>
      )}
    </>
  )
}

function AddStep({ onAdd, onClose }: { onAdd: (t: StepType) => void; onClose: () => void }) {
  return (
    <Window id="scenario-add-step" title="Новый шаг" size={{ w: 480, h: 520 }} mobile="sheet" onClose={onClose}>
      <WindowBody className="space-y-1.5 pt-3">
        {(Object.keys(STEP_TYPES) as StepType[]).map((t) => (
          <button key={t} onClick={() => { onAdd(t); onClose() }} className="block w-full rounded-lg border border-line px-3 py-2 text-left hover:bg-surface2">
            <div className="text-sm font-medium">{STEP_TYPES[t].label}</div>
            <div className="text-xs text-muted">{STEP_TYPES[t].hint}</div>
          </button>
        ))}
      </WindowBody>
    </Window>
  )
}

function JsonEditor({ value, onChange }: { value: Scenario; onChange: (s: Scenario) => void }) {
  const [text, setText] = useState(() => JSON.stringify(value, null, 2))
  const [error, setError] = useState<string | null>(null)
  return (
    <div className="space-y-2">
      <textarea spellCheck={false} className={`${input} min-h-[60vh] resize-y font-mono text-[12px] leading-relaxed`} value={text}
        onChange={(e) => {
          setText(e.target.value)
          try {
            const parsed = JSON.parse(e.target.value)
            if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error('Нужен объект сценария')
            onChange({ ...parsed, id: value.id })
            setError(null)
          } catch (err: any) {
            setError(err.message)
          }
        }} />
      {error && <div className="text-xs text-bad">JSON с ошибкой: {error}</div>}
    </div>
  )
}

export function ScenarioEditor({ id }: { id: string }) {
  const saved = useScenarios((s) => s.scenarios.find((x) => x.id === id))
  const loaded = useScenarios((s) => s.loaded)
  if (!saved) {
    return (
      <div className="flex h-full min-w-0 flex-1 flex-col">
        <PageHeader title="Сценарий" onBack={() => openScenarios({ view: 'list' })} />
        <div className="py-20 text-center text-sm text-muted">{loaded ? 'Сценарий не найден' : <span className="spin-star text-3xl text-accent">✻</span>}</div>
      </div>
    )
  }
  return <EditorForm saved={saved} />
}

function EditorForm({ saved }: { saved: Scenario }) {
  const projects = useStore((s) => s.projects)
  const knownFolders = useStore((s) => s.knownFolders)
  const meta = useStore((s) => s.meta)
  const accounts = useStore((s) => s.accounts)
  const [draft, setDraft] = useState<Scenario>(() => structuredClone(saved))
  const [json, setJson] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [adding, setAdding] = useState(false)
  const [fresh, setFresh] = useState<string | null>(null)
  // status — только для чтения и меняется сервером: в сравнении не участвует
  const dirty = useMemo(() => JSON.stringify({ ...draft, status: null }) !== JSON.stringify({ ...saved, status: null }), [draft, saved])
  // папки проектов и подпапки PROJECT_ROOTS — подсказки для папки репозитория
  const folderOptions = useMemo(() => {
    const out: { value: string; label: string; hint?: string }[] = []
    const add = (option: { value: string; label: string; hint?: string }) => {
      if (option.value && !out.some((item) => foldPath(item.value) === foldPath(option.value))) out.push(option)
    }
    for (const project of projects.filter((item) => !item.hidden)) {
      for (const folder of project.folders) {
        add({
          value: folder.path,
          label: project.folders.length > 1 ? `${project.name} · ${baseName(folder.path)}` : project.name,
          hint: folder.path,
        })
      }
    }
    for (const folder of knownFolders) add({ value: folder.path, label: folder.root ? folder.path : folder.name, hint: folder.root ? undefined : folder.path })
    add({ value: draft.project.cwd, label: draft.project.cwd })
    return out
  }, [projects, knownFolders, draft.project.cwd])
  const linearUsed = !!draft.trigger || draft.steps.some((s) => s.type === 'linear')
  const linear = useLinear(draft.trigger?.team || undefined, linearUsed)

  useEffect(() => {
    if (!dirty) return
    const warn = (e: BeforeUnloadEvent) => { e.preventDefault() }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty])

  const back = () => {
    if (dirty && !confirm('Есть несохранённые изменения. Выйти без сохранения?')) return
    openScenarios({ view: 'list' })
  }

  const up = (patch: Partial<Scenario>) => setDraft({ ...draft, ...patch })
  const upProject = (patch: Partial<Scenario['project']>) => up({ project: { ...draft.project, ...patch } })
  const upWorkspace = (patch: Partial<Scenario['project']['workspace']>) => upProject({ workspace: { ...draft.project.workspace, ...patch } })
  const upStand = (patch: Partial<Stand>) => draft.stand && up({ stand: { ...draft.stand, ...patch } })
  const setStep = (i: number, s: Step) => up({ steps: draft.steps.map((x, k) => (k === i ? s : x)) })
  const move = (i: number, dir: -1 | 1) => {
    const steps = [...draft.steps]
    const j = i + dir
    if (j < 0 || j >= steps.length) return
    ;[steps[i], steps[j]] = [steps[j], steps[i]]
    up({ steps })
  }
  const ids = draft.steps.map((s) => s.id)
  const states = linear.meta?.states.map((s) => s.name) || []

  const save = async () => {
    setBusy(true)
    setError(null)
    try {
      const result = await saveScenario(draft)
      setDraft(structuredClone(result))
      toast('Сценарий сохранён')
    } catch (e: any) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }
  const remove = async () => {
    if (!confirm(`Удалить сценарий «${draft.name}»? Идущие прогоны будут отменены.`)) return
    try {
      await deleteScenario(draft.id)
      openScenarios({ view: 'list' })
    } catch (e: any) {
      toast(e.message)
    }
  }

  return (
    <div className="flex h-full min-w-0 flex-1 flex-col">
      <PageHeader title={draft.name || 'Сценарий'} subtitle={dirty ? 'Есть несохранённые изменения' : 'Редактирование сценария'} onBack={back}
        icon={<Workflow size={16} className="shrink-0 text-accent" />}
        actions={<>
          <button className={`${btn} ${json ? 'bg-surface2 text-fg' : ''}`} onClick={() => setJson(!json)} title="Править как JSON"><Braces size={14} /><span className="max-sm:hidden">JSON</span></button>
          <button className={primary} disabled={busy || !dirty} onClick={save}><Save size={14} /> {busy ? 'Сохранение…' : 'Сохранить'}</button>
        </>} />
      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto layout-content space-y-4 px-4 py-5 max-md:pb-[calc(1.5rem+var(--sab))] md:px-6">
          {error && <div className="whitespace-pre-wrap rounded-xl border border-bad/40 bg-bad/5 px-3.5 py-2.5 text-sm text-bad">{error}</div>}
          {json ? <JsonEditor key={draft.updated} value={draft} onChange={setDraft} /> : (
            <>
              <Section title="Основное">
                <Field title="Название"><input className={input} value={draft.name} onChange={(e) => up({ name: e.target.value })} /></Field>
                <Field title="Описание"><textarea rows={2} className={`${input} resize-y`} value={draft.description} onChange={(e) => up({ description: e.target.value })} /></Field>
              </Section>

              <Section title="Проект и Git" hint="Агенты работают в отдельной рабочей копии (git worktree), основная папка не меняется">
                <Field title="Папка репозитория">
                  <Select className={input} title="Проект" placeholder="Выберите папку…" value={draft.project.cwd} onChange={(cwd) => upProject({ cwd })}
                    options={folderOptions} />
                </Field>
                <div className="grid gap-3 sm:grid-cols-2">
                  <Field title="Базовая ветка" hint="От неё создаются ветки задач"><input className={`${input} font-mono`} value={draft.project.base_branch} onChange={(e) => upProject({ base_branch: e.target.value.trim() })} /></Field>
                  <Field title="Remote"><input className={`${input} font-mono`} value={draft.project.remote} onChange={(e) => upProject({ remote: e.target.value.trim() })} /></Field>
                </div>
                <Field title="Защищённые ветки" hint="Сценарий никогда не пушит и не мержит в них. По одной в строке или через запятую.">
                  <LinesField value={draft.project.protected_branches} onChange={(protected_branches) => upProject({ protected_branches })} placeholder={'prod\nmain'} />
                </Field>
                <div className="grid gap-3 sm:grid-cols-2">
                  <Field title="Скопировать в рабочую копию" hint="Неотслеживаемые файлы: .env и т. п."><LinesField value={draft.project.workspace.copy_files} onChange={(copy_files) => upWorkspace({ copy_files })} placeholder=".env.development.local" /></Field>
                  <Field title="Связать папки" hint="Ссылка на папку основной копии"><LinesField value={draft.project.workspace.link_dirs} onChange={(link_dirs) => upWorkspace({ link_dirs })} placeholder="node_modules" /></Field>
                  <Field title="Установка зависимостей" hint="Если lock-файл ветки отличается"><input className={`${input} font-mono`} placeholder="npm ci" value={draft.project.workspace.install} onChange={(e) => upWorkspace({ install: e.target.value })} /></Field>
                  <Field title="Переменные окружения" hint="Для агентов, команд и стенда"><EnvField value={draft.project.workspace.env} onChange={(env) => upWorkspace({ env })} /></Field>
                </div>
              </Section>

              <Section title="Dev-стенд" hint="Поднимается из рабочей копии для шагов, которым он нужен (например, тестировщика)"
                right={<Toggle on={!!draft.stand} label="Dev-стенд" onChange={(on) => up({ stand: on ? structuredClone(STAND) : null })} />}>
                {draft.stand ? (
                  <>
                    <div className="grid gap-3 sm:grid-cols-[1fr_7rem]">
                      <Field title="Команда"><input className={`${input} font-mono`} value={draft.stand.command} onChange={(e) => upStand({ command: e.target.value })} /></Field>
                      <Field title="Порт"><input type="number" className={input} value={draft.stand.port} onChange={(e) => upStand({ port: num(e.target.value, 3000) })} /></Field>
                    </div>
                    <div className="grid gap-3 sm:grid-cols-[1fr_9rem]">
                      <Field title="Адрес готовности"><input className={`${input} font-mono`} value={draft.stand.url} onChange={(e) => upStand({ url: e.target.value })} /></Field>
                      <Field title="Ждать запуска, с"><input type="number" className={input} value={draft.stand.startup_timeout} onChange={(e) => upStand({ startup_timeout: num(e.target.value, 300) })} /></Field>
                    </div>
                    <Field title="Переменные стенда"><EnvField value={draft.stand.env} onChange={(env) => upStand({ env })} /></Field>
                  </>
                ) : <div className="text-xs text-faint">Стенд не нужен</div>}
              </Section>

              <Section title="Запуск" hint="Вручную сценарий можно запустить всегда"
                right={draft.trigger ? <label className="flex items-center gap-2 text-xs text-muted">Автозапуск <Toggle on={draft.enabled} onChange={(enabled) => up({ enabled })} /></label> : undefined}>
                <TriggerEditor value={draft.trigger} onChange={(trigger) => up({ trigger, ...(trigger ? {} : { enabled: false }) })} linear={linear} />
              </Section>

              <Section title="Ограничения и агенты по умолчанию">
                <div className="grid gap-3 sm:grid-cols-2">
                  <Field title="Одновременно прогонов" hint="Со стендом обычно 1: порт один"><input type="number" min={1} max={10} className={input} value={draft.limits.max_parallel} onChange={(e) => up({ limits: { ...draft.limits, max_parallel: num(e.target.value, 1) } })} /></Field>
                  <Field title="Очередь, не больше"><input type="number" min={1} max={100} className={input} value={draft.limits.max_queue} onChange={(e) => up({ limits: { ...draft.limits, max_queue: num(e.target.value, 10) } })} /></Field>
                  <Field title="Модель">
                    <Select className={input} title="Модель" value={draft.agent_defaults.model} onChange={(model) => up({ agent_defaults: { ...draft.agent_defaults, model } })}
                      options={(meta?.models || []).map((m) => ({ value: m.value, label: m.value === 'default' ? 'По умолчанию' : m.displayName || m.value }))
                        .concat(draft.agent_defaults.model && !(meta?.models || []).some((m) => m.value === draft.agent_defaults.model) ? [{ value: draft.agent_defaults.model, label: draft.agent_defaults.model }] : [])} />
                  </Field>
                  <Field title="Размышление">
                    <Select className={input} title="Размышление" value={draft.agent_defaults.effort} onChange={(effort) => up({ agent_defaults: { ...draft.agent_defaults, effort } })}
                      options={EFFORTS.map((e) => ({ value: e, label: e }))} />
                  </Field>
                  <Field title="Аккаунт Claude" className="sm:col-span-2">
                    <Select className={input} title="Аккаунт" value={draft.agent_defaults.account || ''} onChange={(account) => up({ agent_defaults: { ...draft.agent_defaults, account: account || null } })}
                      options={[{ value: '', label: 'По умолчанию' }, ...accounts.filter((a) => a.engine === 'claude').map((a) => ({ value: a.id, label: a.name, hint: a.email ?? undefined }))]} />
                  </Field>
                </div>
              </Section>

              <section className="space-y-2">
                <div className="flex items-center gap-2">
                  <div className="caption !px-0.5 flex-1">Шаги · {draft.steps.length}</div>
                  <button className={btn} onClick={() => setAdding(true)}><Plus size={14} /> Шаг</button>
                </div>
                {draft.steps.length === 0 && <div className="rounded-xl border border-dashed border-line px-4 py-6 text-center text-sm text-faint">Добавьте первый шаг</div>}
                {draft.steps.map((s, i) => (
                  <StepEditor key={`${i}:${s.type}`} step={s} index={i} count={draft.steps.length} ids={ids} states={states} defaultOpen={fresh === s.id}
                    onChange={(next) => setStep(i, next)} onMove={(dir) => move(i, dir)} onRemove={() => up({ steps: draft.steps.filter((_, k) => k !== i) })} />
                ))}
                {draft.steps.length > 0 && (
                  <button className="flex w-full items-center justify-center gap-1.5 rounded-xl border border-dashed border-line py-2.5 text-sm text-muted hover:border-faint hover:text-fg" onClick={() => setAdding(true)}>
                    <Plus size={14} /> Добавить шаг
                  </button>
                )}
              </section>

              <div className="flex justify-between border-t border-line/60 pt-4">
                <button className={`${btn} hover:text-bad`} onClick={remove}><Trash2 size={14} /> Удалить сценарий</button>
                <button className={primary} disabled={busy || !dirty} onClick={save}><Save size={14} /> Сохранить</button>
              </div>
            </>
          )}
        </div>
      </div>
      {adding && <AddStep onClose={() => setAdding(false)} onAdd={(t) => { const s = newStep(t, ids); setFresh(s.id); up({ steps: [...draft.steps, s] }) }} />}
    </div>
  )
}
