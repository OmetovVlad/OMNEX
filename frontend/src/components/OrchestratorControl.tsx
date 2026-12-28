import { EFFORT_LABELS, EffortControl } from './ModelPicker'
import { setPrefs, setProjectOrchestrator, toast, useStore } from '../store'
import { Network } from '../lib/icons'
import type { ModelInfo, Orchestrator, SessionView } from '../types'

/** Те же значения, что DEFAULTS в backend/app/orchestrator.py. */
const DEFAULTS: Orchestrator = { on: false, model: 'sonnet', effort: 'medium' }

function SwitchRow({ checked, label, hint, onChange }: { checked: boolean; label: string; hint: string; onChange: (value: boolean) => void }) {
  return (
    <button type="button" role="switch" aria-checked={checked} aria-label={label} onClick={() => onChange(!checked)}
      className="flex w-full items-center gap-3 py-1 text-left">
      <span className="min-w-0 flex-1">
        <span className="block text-sm">{label}</span>
        <span className="block text-[11px] leading-snug text-faint">{hint}</span>
      </span>
      <span className={`relative h-5 w-9 shrink-0 rounded-full transition-colors ${checked ? 'bg-accent' : 'bg-line'}`}>
        <span className={`absolute top-0.5 h-4 w-4 rounded-full bg-white shadow transition-all ${checked ? 'left-[18px]' : 'left-0.5'}`} />
      </span>
    </button>
  )
}

/** Режим оркестратора в окне выбора модели: модель чата ведёт работу, код пишут исполнители на модели подешевле. */
export function OrchestratorControl({ view, models }: { view: SessionView; models: ModelInfo[] }) {
  const project = useStore((s) => s.projects.find((item) => item.id === view.projectId))
  const mode = view.prefs.orchestrator ?? DEFAULTS
  const choices = models.filter((m) => m.value !== 'default' && !m.value.startsWith('claude-'))
  const worker = models.find((m) => m.value === mode.model)
  const levels = worker?.supportedEffortLevels || []
  const save = (patch: Partial<Orchestrator>) => setPrefs(view.sid, { orchestrator: { ...mode, ...patch } })
  const saved = project?.orchestrator
  const describe = (value: Orchestrator) => [
    models.find((m) => m.value === value.model)?.displayName || value.model,
    value.effort && `размышление: ${EFFORT_LABELS[value.effort].toLowerCase()}`,
  ].filter(Boolean).join(', ')

  return (
    <div className="border-t border-line/60 px-3 pt-2 pb-3">
      <div className="caption mb-1 flex items-center gap-1.5 px-0"><Network size={12} /> Оркестратор</div>
      <SwitchRow checked={mode.on} label="Режим оркестратора" onChange={(on) => save({ on })}
        hint="Модель чата ставит задачи и проверяет, код пишут исполнители" />
      {mode.on && (
        <>
          <div className="mt-2 mb-1.5 text-[12px] text-muted">Модель исполнителей</div>
          <div role="radiogroup" aria-label="Модель исполнителей" className="flex gap-0.5 rounded-[calc(10px*var(--radius-scale,1))] border border-line/70 bg-bg p-[3px]">
            {choices.map((m) => {
              const on = m.value === mode.model
              return (
                <button key={m.value} type="button" role="radio" aria-checked={on} title={m.displayName}
                  onClick={() => save({ model: m.value, effort: [mode.effort, DEFAULTS.effort].find((l) => l && m.supportedEffortLevels?.includes(l)) || null })}
                  className={`h-7 min-w-0 flex-1 truncate rounded-[calc(7px*var(--radius-scale,1))] px-1 text-xs ${on ? 'bg-surface2 text-fg shadow-[0_1px_2px_rgba(0,0,0,0.25)] ring-1 ring-line' : 'text-faint hover:text-fg'}`}>
                  {m.displayName.split(' ')[0]}
                </button>
              )
            })}
          </div>
          {levels.length > 0 && <EffortControl bare title="Размышление исполнителей" levels={levels} effort={mode.effort} codex={false} running={view.state.running}
            onChange={(level) => save({ effort: level === 'default' ? null : level })} />}
        </>
      )}
      {project && (mode.on || saved) && (
        <div className="mt-2 border-t border-line/60 pt-1.5">
          <SwitchRow checked={!!saved} label="Включать в новых чатах" onChange={(on) => {
            setProjectOrchestrator(project.id, on ? mode : null).catch((e) => toast(e.message))
          }} hint={`Проект «${project.name}»${saved ? ` · ${describe(saved)}` : ''}`} />
        </div>
      )}
    </div>
  )
}
