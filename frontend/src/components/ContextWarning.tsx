import { AlertTriangle, ChevronDown, Layers, Plus, Settings2, Shrink } from '../lib/icons'
import { useRef, useState } from 'react'
import { Dropdown, Select } from './Dropdown'
import { codexInputEstimate } from '../lib/context-cost'
import { tokens } from '../lib/format'
import { compactSession, newSession, toast } from '../store'
import type { SessionView } from '../types'
import { writeSynced } from '../lib/synced'

const STEPS = [25_000, 50_000, 75_000, 100_000, 150_000, 200_000, 300_000, 400_000, 500_000, 600_000, 800_000, 1_000_000]

function getThreshold(key: string, fallback: number) {
  const value = Number(localStorage.getItem(key))
  return Number.isFinite(value) && value > 0 ? value : fallback
}

export function ContextWarning(props: { view: SessionView; cwd: string | null }) {
  // Switching assistants or chats reloads their settings and closes the details.
  if (props.view.engine === 'api') return null // у API-провайдеров нет /compact и окна контекста CLI
  return <Warning key={`${props.view.engine || 'claude'}:${props.view.sid}`} {...props} />
}

function Warning({ view, cwd }: { view: SessionView; cwd: string | null }) {
  const codex = view.engine === 'codex'
  const agent = codex ? 'Codex' : 'Claude'
  const warnKey = codex ? 'ctxWarn:codex' : 'ctxWarn'
  const alertKey = codex ? 'ctxAlert:codex' : 'ctxAlert'
  const [thresholds, setThresholds] = useState(() => {
    const warn = getThreshold(warnKey, codex ? 100_000 : 300_000)
    return { warn, alert: Math.max(warn, getThreshold(alertKey, codex ? 200_000 : 500_000)) }
  })
  const [open, setOpen] = useState(false)
  const more = useRef<HTMLButtonElement>(null)
  const [details, setDetails] = useState(false)
  // An older backend may still be finishing a turn during an update. Its Codex
  // `context` is cumulative spend, so wait for the new context metadata.
  const ctx = codex && view.state.context_usage === undefined ? 0 : view.state.context || 0
  const capacity = codex ? view.state.context_window : null
  const percent = capacity && capacity > 0 ? Math.round(ctx / capacity * 100) : null
  // Keep a warning useful for models with smaller context windows as well.
  const nearLimit = !!capacity && capacity > 0 && ctx / capacity >= .8
  if (ctx < thresholds.warn && !nearLimit) return null

  const strong = ctx >= thresholds.alert || nearLimit
  const usage = view.state.context_usage
  const estimate = codex ? codexInputEstimate(usage, view.state.context_model) : null
  const cachePercent = estimate ? Math.round(estimate.cachePercent * 10) / 10 : null
  const busy = view.state.running || view.state.compacting || view.state.queued > 0

  const changeThreshold = (kind: 'warn' | 'alert', value: number) => {
    const next = { ...thresholds, [kind]: value }
    if (next.warn > next.alert) next[kind === 'warn' ? 'alert' : 'warn'] = value
    // Пороги — общие для всех устройств.
    writeSynced(warnKey, String(next.warn))
    writeSynced(alertKey, String(next.alert))
    setThresholds(next)
  }

  const Icon = strong ? AlertTriangle : Layers
  const hint = nearLimit ? 'окно почти заполнено' : strong ? 'лучше сжать или начать новый чат' : null
  const button = 'flex h-9 shrink-0 items-center gap-1.5 rounded-lg px-2.5 hover:bg-surface2 hover:text-fg disabled:opacity-50 md:h-7 md:px-2'

  // Одна строка в стиле соседних полосок; пояснения и пороги — в меню справа.
  // Подписи скрываются по ширине области чата, а не окна: рядом может быть открыта панель инструментов.
  return (
    <div className="mx-auto mb-1 layout-content shrink-0 px-3 md:px-6" data-context-warning={agent} data-level={strong ? 'alert' : 'note'}>
      <div className="flex items-center gap-0.5 rounded-xl border border-line bg-surface/80 py-0.5 pr-1 pl-3 text-xs text-muted backdrop-blur">
        <Icon size={14} className={`mr-1.5 shrink-0 ${strong ? 'text-warn' : 'text-faint'}`} />
        <div className="min-w-0 flex-1 truncate">
          Контекст <b className={`font-medium tabular-nums ${strong ? 'text-warn' : 'text-fg'}`}>{tokens(ctx)}</b>
          {percent != null && <><span className="@max-lg:hidden"> из {tokens(capacity!)}</span> · {percent}%</>}
          {hint && <span className="text-faint @max-lg:hidden"> — {hint}</span>}
        </div>
        <button type="button" title="Сжать разговор (/compact)" onClick={() => compactSession(view.sid).catch((e) => toast(e.message))} disabled={busy} className={`${button} ${strong ? 'text-fg' : ''}`}>
          <Shrink size={13} /> {view.state.compacting ? 'Сжимаю…' : 'Сжать'}
        </button>
        {cwd && (
          <button type="button" title="Новый чат в этом проекте" aria-label="Новый чат в этом проекте" onClick={() => newSession(cwd, view.engine, [], view.projectId ?? null).catch((e) => toast(e.message))} className={button}>
            <Plus size={13} /> <span className="@max-lg:hidden">Новый чат</span>
          </button>
        )}
        <button ref={more} type="button" title={`Подробнее о контексте ${agent}`} aria-label={`Подробнее о контексте ${agent}`} aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen(!open)} className={button}>
          <Settings2 size={13} />
        </button>
      </div>
      {open && <Dropdown anchor={more} onClose={() => setOpen(false)} side="top" align="end" width={340} title={`Контекст ${agent}`}>
        <div className="space-y-3 px-4 py-2 text-xs text-muted md:px-3.5" data-context-details>
          <p>
            {codex ? 'Большая история увеличивает расход на запросы.' : 'Каждый следующий шаг обрабатывает накопленную историю.'}
            {' '}Сожмите разговор, чтобы продолжить задачу, а для новой задачи начните новый чат.
          </p>
          {/* Список порогов на телефоне — своя шторка: её свайп не должен тянуть и эту. */}
          <div className="grid grid-cols-2 gap-2" onTouchStart={(e) => e.stopPropagation()}>
            {([['Пометка от', 'warn'], ['Предупреждение от', 'alert']] as const).map(([label, kind]) => (
              <div key={kind} className="text-faint">
                {label}
                <Select
                  title={label}
                  value={String(thresholds[kind])}
                  onChange={(s) => changeThreshold(kind, Number(s))}
                  className="mt-1 w-full rounded-lg border border-line bg-bg px-2 py-1.5 text-fg max-md:py-2.5"
                  options={[...new Set([...STEPS, thresholds[kind]])].sort((a, b) => a - b).map((s) => ({ value: String(s), label: tokens(s) }))}
                />
              </div>
            ))}
            <div className="col-span-2 text-faint">Настройки только для {agent}.{codex ? ' При заполнении 80% окна предупреждение появится независимо от порогов.' : ''}</div>
          </div>
          {codex && <div className="border-t border-line/60 pt-2">
            <button type="button" onClick={() => setDetails(!details)} aria-expanded={details} className="flex w-full items-center gap-1 py-1 text-left hover:text-fg max-md:py-2">
              <span className="min-w-0 flex-1">Как считается расход</span>
              {cachePercent != null && <span className="text-faint">кэш {cachePercent}%</span>}
              <ChevronDown size={13} className={`shrink-0 transition-transform ${details ? 'rotate-180' : ''}`} />
            </button>
            {details && <div className="mt-1.5 space-y-2">
              {estimate && usage && <>
                <div className="font-medium text-fg">Последний запрос к модели{view.state.context_model ? ` · ${view.state.context_model}` : ''}</div>
                <dl className="grid grid-cols-[1fr_auto] gap-x-3 gap-y-1">
                  <dt>Вход без кэша</dt><dd>{tokens(estimate.uncached)}</dd>
                  <dt>Вход из кэша · {cachePercent}%</dt><dd>{tokens(estimate.cached)}</dd>
                  <dt>Выход, включая размышления</dt><dd>{tokens(usage.output_tokens || 0)}</dd>
                  {estimate.equivalent != null && <><dt>Эквивалент обычного входа ≈</dt><dd>{tokens(Math.round(estimate.equivalent))}</dd></>}
                </dl>
              </>}
              <p>За одно ваше сообщение Codex может сделать много запросов к модели. Каждый использует текущую историю; повторяющаяся часть может попасть в кэш.</p>
              {estimate?.weight != null && <p>По стандартному тарифу кредитов {view.state.context_model} кэш стоит {Math.round(estimate.weight * 100)}% обычного входа. Оценка выше: вход без кэша + кэш × {estimate.weight}. Ответ оплачивается отдельно.</p>}
              <p>Размер контекста и расход за всю сессию — разные величины. По контексту нельзя точно рассчитать процент подписки: важны модель, кэш, размышления, длина ответа и число запросов.</p>
              <p>Сжатие тоже требует запроса и может изменить кэш. Оно полезно для продолжения длинной задачи; для новой задачи лучше новая сессия.</p>
              <a href="https://learn.chatgpt.com/docs/pricing#token-rates" target="_blank" rel="noreferrer" className="inline-block text-faint underline hover:text-fg">Тарифы Codex · проверено 16.11.2026</a>
            </div>}
          </div>}
        </div>
      </Dropdown>}
    </div>
  )
}
