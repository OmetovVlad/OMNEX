import { Brain, Check, ChevronDown, Network } from '../lib/icons'
import { useRef, useState } from 'react'
import { setPrefs, useSessionAccountId, useStore } from '../store'
import { Dropdown } from './Dropdown'
import { OrchestratorControl } from './OrchestratorControl'
import type { ModelInfo, SessionView } from '../types'

/** Чип верхней строки на телефоне: 36px на вид, 44px под пальцем (-5px с учётом рамки). */
export const CHIP = "relative h-9 border border-line px-2 after:absolute after:inset-x-0 after:-inset-y-[5px] after:content-['']"

const EFFORT_ORDER = ['low', 'medium', 'high', 'xhigh', 'max', 'ultra']

/** Уровень размышления значком: 5 делений, как уровень сигнала. «Авто» — буква A в рамке. */
export function EffortBars({ effort, size = 14 }: { effort: string | null; size?: number }) {
  if (!effort) return <EffortAuto size={size} />
  const level = EFFORT_ORDER.indexOf(effort) + 1
  return (
    <svg width={size} height={size} viewBox="0 0 15 14" aria-hidden className="shrink-0">
      {[0, 1, 2, 3, 4].map((i) => (
        <rect
          key={i}
          x={i * 3}
          y={12 - (i + 1) * 2.4}
          width="2"
          height={(i + 1) * 2.4}
          rx="0.6"
          fill="currentColor"
          opacity={i < level ? 1 : 0.25}
        />
      ))}
    </svg>
  )
}

/** Значок режима «Авто»: буква A в скруглённой рамке. */
function EffortAuto({ size = 14 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 14 14" aria-hidden className="shrink-0" fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round">
      <rect x="0.75" y="0.75" width="12.5" height="12.5" rx="3" />
      <path d="M4.3 10.2 7 3.8l2.7 6.4M5.3 8h3.4" />
    </svg>
  )
}

export const EFFORT_LABELS: Record<string, string> = {
  low: 'Низкий',
  medium: 'Средний',
  high: 'Высокий',
  xhigh: 'Очень высокий',
  max: 'Максимум',
  ultra: 'Ультра',
}

const EFFORT_HINTS: Record<string, string> = {
  low: 'быстрее и дешевле, для простых задач',
  medium: 'баланс скорости и качества',
  high: 'глубже продумывает решения',
  xhigh: 'для сложных задач',
  max: 'максимум размышлений, медленнее всего',
  ultra: 'предельный уровень (Codex)',
}

const RU_DESC: Record<string, string> = {
  opus: 'Для сложной и повседневной работы',
  sonnet: 'Экономнее всего на простых задачах',
  fable: 'Для самых трудных задач',
  haiku: 'Самые быстрые ответы',
}

function describe(m: ModelInfo, api = false): string {
  if (api) return [m.value !== m.displayName ? m.value : '', m.vision === false ? 'без картинок' : ''].filter(Boolean).join(' · ')
  if (m.value === 'default') {
    const name = m.description?.split('·')[0].trim()
    return name ? `${name} · рекомендуется` : 'Рекомендуется'
  }
  return RU_DESC[m.value] || m.description || ''
}

export function modelLabel(models: ModelInfo[], value: string | null): string {
  const m = models.find((x) => x.value === (value || 'default'))
  if (!m) return value || 'По умолчанию'
  if (m.value === 'default') return m.description?.split('·')[0].trim() || 'По умолчанию'
  return m.displayName
}

/** Выбор модели и уровня размышления — как в Claude Desktop. */
export function ModelPicker({ view, chip = false }: { view: SessionView; chip?: boolean }) {
  const isApi = view.engine === 'api'
  // У API-провайдера свой список моделей; у Claude и Codex — модели их CLI.
  const provider = useSessionAccountId(view.sid, 'api')
  const providerAccount = useStore((s) => s.accounts.find((a) => a.id === provider))
  const providerModels = useStore((s) => s.accounts.find((a) => a.id === provider)?.models)
  const cliModels = useStore((s) => (view.engine === 'codex' ? s.meta?.codex_models : s.meta?.models))
  const models = (isApi ? providerModels : cliModels) || []
  const onlyManual = providerAccount?.only_manual_models ?? false
  const [open, setOpen] = useState(false)
  const [more, setMore] = useState(false)
  const [query, setQuery] = useState('')
  const btn = useRef<HTMLButtonElement>(null)
  // У провайдера «По умолчанию» нет: без выбора берётся первая модель списка.
  const apiCurrent = isApi ? models.find((m) => m.value === view.prefs.model) || models.find((m) => m.value === view.state.model) || models[0] : undefined
  const value = isApi ? apiCurrent?.value || 'default' : view.prefs.model || 'default'
  const q = query.trim().toLowerCase()
  // основные — алиасы (opus, sonnet…), прошлые версии — полные идентификаторы claude-…
  const apiOnly = isApi ? (onlyManual ? models.filter((m) => m.manual) : models) : models
  const main = isApi ? apiOnly.filter((m) => !q || `${m.displayName} ${m.value}`.toLowerCase().includes(q)) : models.filter((m) => !m.value.startsWith('claude-'))
  const legacy = isApi ? [] : models.filter((m) => m.value.startsWith('claude-'))
  const row = (m: ModelInfo) => (
    <button
      key={m.value}
      onClick={() => setPrefs(view.sid, { model: m.value, ...(view.prefs.effort && !m.supportedEffortLevels?.includes(view.prefs.effort) ? { effort: 'default' } : {}) })}
      className="flex w-full items-start gap-2 px-4 py-2.5 text-left hover:bg-surface2 md:px-3 md:py-2"
    >
      <div className="min-w-0 flex-1">
        <div className="text-sm">{m.value === 'default' && !isApi ? 'По умолчанию' : m.displayName}</div>
        {describe(m, isApi) && <div className="text-[11px] leading-snug text-faint">{describe(m, isApi)}</div>}
      </div>
      {m.value === value && <Check size={15} className="mt-0.5 shrink-0 text-accent" />}
    </button>
  )
  const current = models.find((m) => m.value === value)
  const levels = current?.supportedEffortLevels || []
  const effort = view.prefs.effort
  const lead = view.prefs.orchestrator?.on ? view.prefs.orchestrator : null

  return (
    <div className={chip ? 'flex min-w-[72px] flex-[0_1_auto]' : 'relative min-w-0'}>
      <button
        ref={btn}
        onClick={() => setOpen(!open)}
        className={`flex items-center gap-1 rounded-full text-xs hover:bg-surface2 hover:text-fg ${chip ? `${CHIP} w-full justify-center` : 'max-w-full px-2.5 py-1'} ${open ? 'bg-surface2 text-fg' : 'text-muted'}`}
      >
        <span className={`min-w-0 truncate ${chip ? '' : 'max-w-[7rem]'}`}>{isApi ? apiCurrent?.displayName || 'Нет моделей' : modelLabel(models, value)}</span>
        <span title={effort ? `Размышление: ${EFFORT_LABELS[effort]}` : 'Размышление: авто'} className="flex shrink-0">
          <EffortBars effort={effort} />
        </span>
        {lead && <span title={`Режим оркестратора: код пишет ${modelLabel(models, lead.model)}`} className="flex shrink-0 text-accent">
          <Network size={14} aria-label="Режим оркестратора включён" />
        </span>}
        {!chip && <ChevronDown size={12} className="shrink-0 opacity-60" />}
      </button>
      {open && (
        <Dropdown anchor={btn} onClose={() => setOpen(false)} side="top" width={288}>
            <div className="caption px-3 pt-2.5 pb-1">Модель</div>
            {isApi && models.length > 8 && (
              <div className="px-3 pb-1.5">
                <input autoFocus value={query} onChange={(e) => setQuery(e.target.value)} placeholder={`Поиск среди ${models.length} моделей`}
                  className="w-full rounded-md border border-line bg-bg px-2 py-1 text-xs outline-none focus:border-accent" />
              </div>
            )}
            {isApi && !models.length && <div className="px-3 pb-2.5 text-xs text-faint">У провайдера нет моделей. Обновите список в разделе «API-провайдеры».</div>}
            <div className={`pb-1 ${isApi ? 'max-h-[50vh] overflow-y-auto overscroll-contain' : ''}`}>
              {main.map(row)}
              {isApi && q && !main.length && <div className="px-3 py-2 text-xs text-faint">Ничего не найдено</div>}
              {legacy.length > 0 && (
                <>
                  <button onClick={() => setMore(!more)} className="flex w-full items-center gap-1 px-3 py-2 text-left text-xs text-muted hover:text-fg">
                    <ChevronDown size={12} className={`transition-transform ${more ? '' : '-rotate-90'}`} />
                    Другие модели ({legacy.length})
                  </button>
                  {(more || legacy.some((m) => m.value === value)) && legacy.map(row)}
                </>
              )}
            </div>
            {levels.length > 0 && <EffortControl levels={levels} effort={effort} codex={view.engine === 'codex'} running={view.state.running}
              onChange={(l) => setPrefs(view.sid, { effort: l })} />}
            {models.length > 0 && <OrchestratorControl view={view} models={models}
              current={isApi ? apiCurrent?.value || null : view.prefs.model || view.state.model} />}
        </Dropdown>
      )}
    </div>
  )
}

/** Уровень размышления — сегментированный переключатель: общая дорожка, выбранный сегмент приподнят. */
export function EffortControl({ levels, effort, codex, running, onChange, title = 'Уровень размышления', bare = false }: {
  levels: string[]; effort?: string | null; codex: boolean; running: boolean; onChange: (level: string) => void
  title?: string
  bare?: boolean // уровень исполнителей внутри раздела «Оркестратор»: без рамки раздела и без «Авто»
}) {
  const [hover, setHover] = useState<string | null>(null)
  const selected = effort || 'default'
  const options = bare && effort ? levels : ['default', ...levels]
  const shown = hover || selected
  const label = (l: string) => (l === 'default' ? 'Авто' : EFFORT_LABELS[l] || l)
  const hint = (l: string) => (l === 'default' ? (codex ? 'уровень из настроек Codex' : 'Claude сам решает, сколько думать') : EFFORT_HINTS[l] || '')
  const move = (step: number) => onChange(options[(options.indexOf(selected) + step + options.length) % options.length])
  return (
    <div className={bare ? 'mt-2.5' : 'border-t border-line/60 px-3 pt-2.5 pb-3'}>
      {bare ? <div className="mb-1.5 text-[12px] text-muted">{title}</div>
        : <div className="caption mb-2 flex items-center gap-1.5 px-0"><Brain size={12} /> {title}</div>}
      <div role="radiogroup" aria-label={title} className="flex gap-0.5 rounded-[calc(10px*var(--radius-scale,1))] border border-line/70 bg-bg p-[3px]"
        onKeyDown={(e) => {
          if (e.key === 'ArrowRight' || e.key === 'ArrowDown') { e.preventDefault(); move(1) }
          else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') { e.preventDefault(); move(-1) }
        }}>
        {options.map((l) => {
          const on = l === selected
          return (
            <button key={l} type="button" role="radio" aria-checked={on} aria-label={label(l)} title={label(l)} tabIndex={on ? 0 : -1}
              onClick={() => onChange(l)} onMouseEnter={() => setHover(l)} onMouseLeave={() => setHover(null)}
              className={`flex h-7 min-w-0 flex-1 items-center justify-center rounded-[calc(7px*var(--radius-scale,1))] ${on ? 'bg-surface2 text-fg shadow-[0_1px_2px_rgba(0,0,0,0.25)] ring-1 ring-line' : 'text-faint hover:text-fg'}`}>
              {l === 'default' ? <EffortAuto size={13} /> : <EffortBars effort={l} size={13} />}
            </button>
          )
        })}
      </div>
      {/* Все подписи лежат в одной ячейке грида, видна только текущая: высота блока
          всегда равна самой длинной подписи, и панель не прыгает при наведении. */}
      <div className="mt-2 grid text-[12px] leading-snug" aria-live="polite">
        {options.map((l) => (
          <div key={l} className={`[grid-area:1/1] ${l === shown ? '' : 'invisible'}`}>
            <span className="font-medium text-fg">{label(l)}</span>
            {hint(l) && <span className="text-faint"> — {hint(l)}</span>}
            {running && <span className={`text-faint ${hover ? 'invisible' : ''}`}> · применится со следующего сообщения</span>}
          </div>
        ))}
      </div>
    </div>
  )
}
