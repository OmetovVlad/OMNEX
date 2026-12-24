import { AlertTriangle, ChevronDown, Layers, Plus, Settings2, Shrink } from '../lib/icons'
import { useState } from 'react'
import { Select } from './Dropdown'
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
  const [settings, setSettings] = useState(false)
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

  return (
    <div className="mx-auto mb-1 layout-content shrink-0 px-3 md:px-6" data-context-warning={agent}>
      <div className={`rounded-xl border px-3 py-2 text-xs ${strong ? 'border-warn/40 bg-warn/[0.07]' : 'border-line bg-surface/80'}`}>
        <div className="flex items-start gap-2">
          {strong ? <AlertTriangle size={14} className="mt-0.5 shrink-0 text-warn" /> : <Layers size={14} className="mt-0.5 shrink-0 text-faint" />}
          <div className="min-w-0 flex-1">
            <div className={strong ? 'text-fg' : 'text-muted'}>
              {codex ? 'Большой контекст Codex: ' : 'Сессия большая: '}
              <b>{tokens(ctx)}</b> токенов{percent != null ? <> из {tokens(capacity!)} · {percent}% окна.</> : ' контекста.'}
            </div>
            <div className="mt-0.5 text-faint">
              {codex
                ? <>{cachePercent != null ? <>Кэш последнего запроса: {cachePercent}%. </> : ''}{nearLimit ? 'Окно почти заполнено — сожмите контекст.' : 'Большая история увеличивает расход на запросы.'}</>
                : 'Каждый следующий шаг обрабатывает накопленную историю.'}
            </div>
            {strong && !nearLimit && <div className="mt-0.5 text-faint">Сожмите разговор или начните новую сессию для новой задачи.</div>}
          </div>
          <button title={`Пороги предупреждения ${agent}`} aria-expanded={settings} onClick={() => setSettings(!settings)} className="shrink-0 rounded-sm p-0.5 text-faint hover:text-fg">
            <Settings2 size={13} />
          </button>
        </div>
        <div className="mt-1.5 flex flex-wrap gap-1.5 pl-[22px]">
          <button onClick={() => compactSession(view.sid).catch((e) => toast(e.message))} disabled={busy} className="flex items-center gap-1 rounded-md bg-surface2 px-2 py-1 hover:bg-line disabled:opacity-50">
            <Shrink size={12} /> {view.state.compacting ? 'Сжимаю…' : 'Сжать (/compact)'}
          </button>
          {cwd && (
            <button onClick={() => newSession(cwd, view.engine, [], view.projectId ?? null).catch((e) => toast(e.message))} className="flex items-center gap-1 rounded-md bg-surface2 px-2 py-1 hover:bg-line">
              <Plus size={12} /> Новая сессия в этом проекте
            </button>
          )}
          {codex && <button onClick={() => setDetails(!details)} aria-expanded={details} className="flex items-center gap-1 rounded-md px-2 py-1 text-faint hover:text-fg">
            Как считается расход <ChevronDown size={12} className={details ? 'rotate-180' : ''} />
          </button>}
        </div>
        {(settings || details) && <div className="mt-2 max-h-[30dvh] overflow-y-auto overscroll-contain border-t border-line/60 pt-2 pl-[22px]">
          {settings && <div className="grid grid-cols-2 gap-2">
            {([['Пометка от', 'warn'], ['Предупреждение от', 'alert']] as const).map(([label, kind]) => (
              <div key={kind} className="text-faint">
                {label}
                <Select
                  title={label}
                  value={String(thresholds[kind])}
                  onChange={(s) => changeThreshold(kind, Number(s))}
                  className="mt-0.5 w-full rounded-md border border-line bg-bg px-1.5 py-1 text-fg"
                  options={[...new Set([...STEPS, thresholds[kind]])].sort((a, b) => a - b).map((s) => ({ value: String(s), label: tokens(s) }))}
                />
              </div>
            ))}
            <div className="col-span-2 text-faint">Настройки только для {agent}.{codex ? ' При заполнении 80% окна предупреждение появится независимо от порогов.' : ''}</div>
          </div>}
          {codex && details && <div className={`${settings ? 'mt-3' : ''} space-y-2 text-muted`}>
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
    </div>
  )
}
