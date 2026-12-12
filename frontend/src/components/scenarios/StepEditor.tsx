import { useState } from 'react'
import { ArrowDown, ArrowUp, ChevronRight, Trash2 } from '../../lib/icons'
import { Select } from '../Dropdown'
import { useStore } from '../../store'
import type { Step } from '../../scenarios/types'
import { EnvField, Field, Toggle } from './ui'
import { FAILURE_OUTCOMES, input, OUTCOME_LABEL, stepOutcomes, STEP_TYPES } from '../../scenarios/labels'


const EFFORTS = ['', 'low', 'medium', 'high', 'xhigh', 'max']
const TARGET_LABEL: Record<string, string> = { '@next': 'следующий шаг', '@end': 'завершить', '@fail': 'завершить с ошибкой', '@ask': 'спросить меня', '@skip': 'пропустить прогон' }

function Choice<T extends string>({ value, options, onChange }: { value: T; options: [T, string][]; onChange: (v: T) => void }) {
  return (
    <div className="flex flex-wrap gap-1">
      {options.map(([v, l]) => (
        <button key={v} type="button" onClick={() => onChange(v)}
          className={`rounded-md border px-2.5 py-1 text-xs ${value === v ? 'border-accent bg-accent/15 text-fg' : 'border-line text-muted hover:border-faint'}`}>{l}</button>
      ))}
    </div>
  )
}

const num = (v: string, fallback: number) => (Number.isFinite(+v) && v !== '' ? +v : fallback)

function AgentConfig({ c, up, states: _states }: { c: Record<string, any>; up: (p: Record<string, any>) => void; states: string[] }) {
  const meta = useStore((s) => s.meta)
  const accounts = useStore((s) => s.accounts)
  return (
    <>
      <Field title="Промпт" hint={<>Шаблоны: <code>{'{{issue.identifier}}'}</code>, <code>{'{{issue.description}}'}</code>, <code>{'{{steps.<id>.output}}'}</code>, <code>{'{{feedback}}'}</code>. Вердикт агент пишет первой строкой: «Вердикт: ✅ …».</>}>
        <textarea rows={12} className={`${input} resize-y font-mono text-[12.5px] leading-relaxed`} value={c.prompt || ''} onChange={(e) => up({ prompt: e.target.value })} />
      </Field>
      <div className="grid gap-3 sm:grid-cols-3">
        <Field title="Модель">
          <Select className={input} title="Модель" value={c.model || ''} onChange={(model) => up({ model })}
            options={[{ value: '', label: 'Как в сценарии' }, ...(meta?.models || []).filter((m) => m.value !== 'default').map((m) => ({ value: m.value, label: m.displayName || m.value }))]} />
        </Field>
        <Field title="Размышление">
          <Select className={input} title="Уровень размышления" value={c.effort || ''} onChange={(effort) => up({ effort })}
            options={EFFORTS.map((e) => ({ value: e, label: e || 'Как в сценарии' }))} />
        </Field>
        <Field title="Аккаунт">
          <Select className={input} title="Аккаунт" value={c.account || ''} onChange={(account) => up({ account: account || null })}
            options={[{ value: '', label: 'Как в сценарии' }, ...accounts.filter((a) => a.engine === 'claude').map((a) => ({ value: a.id, label: a.name, hint: a.email ?? undefined }))]} />
        </Field>
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field title="Папка" hint="Рабочая копия задачи; свежая копия базовой ветки или основная папка — только для чтения">
          <Choice value={c.cwd || 'workspace'} options={[['workspace', 'Рабочая копия'], ['base', 'Копия базовой ветки'], ['project', 'Основная папка']]} onChange={(cwd) => up({ cwd, ...(cwd !== 'workspace' ? { access: 'read' } : {}) })} />
        </Field>
        <Field title="Доступ" hint="«Только чтение» запрещает правки и команды">
          <Choice value={c.access || 'write'} options={[['write', 'Правки и команды'], ['read', 'Только чтение']]} onChange={(access) => up({ access })} />
        </Field>
        <Field title="Сессия" hint="«Продолжать» — повторные заходы в шаг идут в тот же чат с контекстом">
          <Choice value={c.session || 'new'} options={[['new', 'Каждый раз новая'], ['continue', 'Продолжать']]} onChange={(session) => up({ session })} />
        </Field>
        <Field title="Проверка после шага" hint="«Дерево не меняется» — для склейки коммитов: при расхождении ветка откатывается">
          <Choice value={c.guard || ''} options={[['', 'Нет'], ['same_tree', 'Дерево не меняется']]} onChange={(guard) => up({ guard })} />
        </Field>
      </div>
      <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
        <label className="flex items-center gap-2 text-sm text-muted"><Toggle on={!!c.stand} onChange={(stand) => up({ stand })} /> Нужен dev-стенд</label>
        <label className="flex items-center gap-2 whitespace-nowrap text-sm text-muted">Лимит времени
          <input type="number" min={1} className={`${input} w-24`} value={c.timeout ?? 120} onChange={(e) => up({ timeout: num(e.target.value, 120) })} /> мин
        </label>
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field title="Вердикты (исход=маркер)" hint="Например accepted=✅, changes=🔁, question=❓. Исход — ключ, который встретился в строке «Вердикт:».">
          <EnvField value={c.verdicts || {}} onChange={(verdicts) => up({ verdicts })} placeholder={'accepted=✅\nquestion=❓'} />
        </Field>
        <Field title="Извлечь поля (имя=regex)" hint="Первая группа попадёт в steps.<id>.data.<имя>">
          <EnvField value={c.extract || {}} onChange={(extract) => up({ extract })} placeholder={'branch=^Ветка:\\s*(\\S+)'} />
        </Field>
      </div>
    </>
  )
}

function Config({ step, up, states }: { step: Step; up: (p: Record<string, any>) => void; states: string[] }) {
  const c = step.config
  switch (step.type) {
    case 'agent':
      return <AgentConfig c={c} up={up} states={states} />
    case 'command':
      return (
        <>
          <Field title="Команда" hint="Выполняется в cmd на ПК. Код выхода 0 — исход pass, иначе fail.">
            <input className={`${input} font-mono`} placeholder="npx tsc --noEmit" value={c.run || ''} onChange={(e) => up({ run: e.target.value })} />
          </Field>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field title="Папка"><Choice value={c.cwd || 'workspace'} options={[['workspace', 'Рабочая копия'], ['base', 'Копия базовой ветки'], ['project', 'Основная папка']]} onChange={(cwd) => up({ cwd })} /></Field>
            <Field title="Лимит времени, мин"><input type="number" min={1} className={input} value={c.timeout ?? 20} onChange={(e) => up({ timeout: num(e.target.value, 20) })} /></Field>
          </div>
        </>
      )
    case 'approval':
      return (
        <>
          <Field title="Заголовок"><input className={input} value={c.title || ''} onChange={(e) => up({ title: e.target.value })} /></Field>
          <Field title="Текст для вас (Markdown, шаблоны)">
            <textarea rows={6} className={`${input} resize-y font-mono text-[12.5px]`} value={c.body || ''} onChange={(e) => up({ body: e.target.value })} />
          </Field>
          <Field title="Редактируемый текст" hint="Если задан — вы сможете поправить его перед «ОК» (например, черновик ответа). Результат — steps.<id>.data.text.">
            <div className="mb-1.5"><Toggle on={c.edit !== null && c.edit !== undefined} onChange={(on) => up({ edit: on ? '' : null })} /></div>
            {c.edit !== null && c.edit !== undefined && (
              <textarea rows={3} className={`${input} resize-y font-mono text-[12.5px]`} value={c.edit} onChange={(e) => up({ edit: e.target.value })} placeholder="{{steps.answer.data.draft}}" />
            )}
          </Field>
          <label className="flex items-center gap-2 text-sm text-muted"><Toggle on={c.diff !== false} onChange={(diff) => up({ diff })} /> Показывать изменения ветки</label>
        </>
      )
    case 'git':
      return (
        <>
          <Field title="Действие">
            <Choice value={c.action || 'prepare'} onChange={(action) => up({ action })}
              options={[['prepare', 'Рабочая копия и ветка'], ['push', 'Push ветки'], ['merge', 'Merge в ветку'], ['cleanup', 'Убрать рабочую копию']]} />
          </Field>
          {c.action === 'prepare' && (
            <div className="grid gap-3 sm:grid-cols-2">
              <Field title="Ветка" hint="Шаблон, например {{steps.triage.data.branch}}"><input className={`${input} font-mono`} value={c.branch || ''} onChange={(e) => up({ branch: e.target.value })} /></Field>
              <Field title="От ветки" hint="Пусто — базовая ветка проекта"><input className={`${input} font-mono`} value={c.base || ''} onChange={(e) => up({ base: e.target.value })} /></Field>
              <label className="flex items-center gap-2 text-sm text-muted sm:col-span-2"><Toggle on={!!c.find_existing} onChange={(find_existing) => up({ find_existing })} /> Взять существующую ветку задачи, если она есть</label>
            </div>
          )}
          {c.action === 'merge' && (
            <Field title="Целевая ветка" hint="Защищённые ветки проекта выбрать нельзя"><input className={`${input} font-mono`} placeholder="test" value={c.target || ''} onChange={(e) => up({ target: e.target.value })} /></Field>
          )}
        </>
      )
    case 'linear':
      return (
        <>
          <Field title="Действие">
            <Choice value={c.action || 'state'} onChange={(action) => up({ action })} options={[['state', 'Сменить статус'], ['comment', 'Комментарий'], ['reply', 'Ответ в треде']]} />
          </Field>
          {c.action === 'state' ? (
            <Field title="Статус">
              {states.length
                ? <Select className={input} title="Статус" value={c.state || ''} onChange={(state) => up({ state })} options={states.map((s) => ({ value: s, label: s }))} />
                : <input className={input} placeholder="Test" value={c.state || ''} onChange={(e) => up({ state: e.target.value })} />}
            </Field>
          ) : (
            <Field title="Текст (Markdown, шаблоны)">
              <textarea rows={5} className={`${input} resize-y font-mono text-[12.5px]`} value={c.body || ''} onChange={(e) => up({ body: e.target.value })} />
            </Field>
          )}
        </>
      )
    case 'wait_ci':
      return (
        <div className="grid gap-3 sm:grid-cols-3">
          <Field title="Ветка"><input className={`${input} font-mono`} placeholder="test" value={c.branch || ''} onChange={(e) => up({ branch: e.target.value })} /></Field>
          <Field title="Коммит"><input className={`${input} font-mono`} placeholder="{{steps.merge_test.data.sha}}" value={c.sha || ''} onChange={(e) => up({ sha: e.target.value })} /></Field>
          <Field title="Ждать, мин"><input type="number" min={1} className={input} value={c.timeout ?? 40} onChange={(e) => up({ timeout: num(e.target.value, 40) })} /></Field>
        </div>
      )
    case 'wait_reply':
      return (
        <Field title="Ждать ответа, часов" hint="Новый комментарий в задаче не от вас — исход replied, текст попадёт в {{feedback}}">
          <input type="number" min={1} className={`${input} w-32`} value={c.timeout ?? 168} onChange={(e) => up({ timeout: num(e.target.value, 168) })} />
        </Field>
      )
    case 'notify':
      return (
        <>
          <Field title="Текст"><textarea rows={3} className={`${input} resize-y`} value={c.text || ''} onChange={(e) => up({ text: e.target.value })} /></Field>
          <Field title="Уровень"><Choice value={c.level || 'info'} options={[['info', 'Информация'], ['warn', 'Предупреждение']]} onChange={(level) => up({ level })} /></Field>
        </>
      )
  }
}

export function StepEditor({ step, index, count, ids, states, onChange, onMove, onRemove, defaultOpen }: {
  step: Step
  index: number
  count: number
  ids: string[]
  states: string[]
  onChange: (s: Step) => void
  onMove: (dir: -1 | 1) => void
  onRemove: () => void
  defaultOpen?: boolean
}) {
  const [open, setOpen] = useState(!!defaultOpen)
  const up = (patch: Partial<Step>) => onChange({ ...step, ...patch })
  const upConfig = (patch: Record<string, any>) => onChange({ ...step, config: { ...step.config, ...patch } })
  const targets = [
    ...Object.entries(TARGET_LABEL).map(([value, label]) => ({ value, label })),
    ...ids.filter((id) => id !== step.id).map((id) => ({ value: id, label: `→ ${id}` })),
  ]
  const outcomes = stepOutcomes(step)
  const badId = !/^[a-z][a-z0-9_]{0,39}$/.test(step.id) || ids.filter((id) => id === step.id).length > 1
  return (
    <div className="rounded-xl border border-line bg-surface">
      <div className="flex items-center gap-1 px-2 py-1.5">
        <button className="flex min-w-0 flex-1 items-center gap-2 rounded-md px-1.5 py-1 text-left hover:bg-surface2/60" onClick={() => setOpen(!open)}>
          <ChevronRight size={14} className={`shrink-0 text-faint transition-transform ${open ? 'rotate-90' : ''}`} />
          <span className="meta shrink-0">{index + 1}</span>
          <span className="shrink-0 rounded-full border border-line px-1.5 py-px text-[10px] text-muted">{STEP_TYPES[step.type]?.label || step.type}</span>
          <span className="min-w-0 truncate text-sm font-medium">{step.title || step.id}</span>
          <span className={`meta shrink-0 max-sm:hidden ${badId ? '!text-bad' : ''}`}>{step.id}</span>
          {step.when && <span className="shrink-0 text-[10px] text-faint max-sm:hidden">если…</span>}
        </button>
        <button aria-label="Выше" title="Выше" disabled={index === 0} onClick={() => onMove(-1)} className="rounded-md p-1.5 text-muted hover:bg-surface2 disabled:opacity-30"><ArrowUp size={14} /></button>
        <button aria-label="Ниже" title="Ниже" disabled={index === count - 1} onClick={() => onMove(1)} className="rounded-md p-1.5 text-muted hover:bg-surface2 disabled:opacity-30"><ArrowDown size={14} /></button>
        <button aria-label="Удалить шаг" title="Удалить шаг" onClick={() => confirm(`Удалить шаг «${step.title || step.id}»?`) && onRemove()} className="rounded-md p-1.5 text-muted hover:bg-surface2 hover:text-bad"><Trash2 size={14} /></button>
      </div>
      {open && (
        <div className="space-y-3 border-t border-line/60 p-4">
          <div className="grid gap-3 sm:grid-cols-[1fr_12rem]">
            <Field title="Название"><input className={input} value={step.title} onChange={(e) => up({ title: e.target.value })} /></Field>
            <Field title="Id" hint={badId ? <span className="text-bad">латиница, цифры и _, уникальный</span> : undefined}>
              <input className={`${input} font-mono`} value={step.id} onChange={(e) => up({ id: e.target.value.trim() })} />
            </Field>
          </div>
          <div className="text-[11px] text-faint">{STEP_TYPES[step.type]?.hint}</div>
          <Config step={step} up={upConfig} states={states} />
          <div className="grid gap-3 sm:grid-cols-[1fr_9rem]">
            <Field title="Условие выполнения" hint={<>Пусто — всегда. Например <code>{"issue.state == 'Todo'"}</code> или <code>{"not files('docs/specs/' + issue.identifier + '-*.md')"}</code></>}>
              <input className={`${input} font-mono text-[12.5px]`} value={step.when} onChange={(e) => up({ when: e.target.value })} />
            </Field>
            <Field title="Макс. заходов"><input type="number" min={1} max={50} className={input} value={step.max_visits} onChange={(e) => up({ max_visits: num(e.target.value, 5) })} /></Field>
          </div>
          <div>
            <div className="mb-1 text-xs font-medium text-muted">Переходы по исходу</div>
            <div className="divide-y divide-line/50 rounded-lg border border-line/70">
              {outcomes.map((o) => {
                const value = step.on[o] || ''
                const fallback = FAILURE_OUTCOMES.has(o) ? '@ask' : '@next'
                return (
                  <div key={o} className="flex items-center gap-2 px-3 py-1.5">
                    <span className="w-36 shrink-0 truncate text-xs">
                      <span className="font-mono">{o}</span>
                      {OUTCOME_LABEL[o] && <span className="text-faint"> · {OUTCOME_LABEL[o]}</span>}
                    </span>
                    <Select className={`${input} !py-1.5 text-xs`} title={`Исход ${o}`} value={value}
                      onChange={(v) => { const on = { ...step.on }; if (v) on[o] = v; else delete on[o]; up({ on }) }}
                      options={[{ value: '', label: `по умолчанию (${TARGET_LABEL[fallback]})` }, ...targets]} />
                  </div>
                )
              })}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
