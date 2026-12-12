/** Подписи, константы и чистые функции раздела «Сценарии». */
import type { RunStatus, Scenario, Step, StepStatus, StepType } from './types'

export const input = 'w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm outline-none placeholder:text-faint focus:border-faint'
export const label = 'mb-1 block text-xs font-medium text-muted'
export const chip = (on: boolean) => `rounded-full border px-3 py-1 text-xs ${on ? 'border-accent bg-accent/15 text-fg' : 'border-line text-muted hover:border-faint'}`
export const primary = 'flex items-center gap-1.5 rounded-lg bg-accent px-3 py-1.5 text-sm font-medium text-on-accent hover:bg-accent-hi disabled:opacity-50'
export const btn = 'flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-sm text-muted hover:bg-surface2 disabled:opacity-50'

export const RUN_STATUS: Record<RunStatus, { label: string; cls: string }> = {
  queued: { label: 'В очереди', cls: 'border-line text-muted' },
  running: { label: 'Идёт', cls: 'border-accent/40 bg-accent/10 text-accent' },
  waiting: { label: 'Ожидание', cls: 'border-line text-muted' },
  done: { label: 'Готово', cls: 'border-ok/40 bg-ok/10 text-ok' },
  failed: { label: 'Ошибка', cls: 'border-bad/40 bg-bad/10 text-bad' },
  cancelled: { label: 'Отменён', cls: 'border-line text-faint' },
  skipped: { label: 'Пропущен', cls: 'border-line text-faint' },
}

export const WAIT_KIND: Record<string, string> = {
  approval: 'Нужна ваша проверка',
  ask: 'Нужен ваш ответ',
  permission: 'Агент ждёт разрешения в чате',
  port: 'Порт стенда занят',
  limits: 'Ждём сброса лимита',
  ci: 'Ждём CI',
  reply: 'Ждём ответа в Linear',
  queue: 'В очереди',
  visits: 'Исчерпан лимит кругов',
}

export const STEP_STATUS: Record<StepStatus, { label: string; dot: string }> = {
  running: { label: 'выполняется', dot: 'bg-accent animate-pulse' },
  waiting: { label: 'ждёт', dot: 'bg-warn' },
  done: { label: 'готово', dot: 'bg-ok' },
  failed: { label: 'ошибка', dot: 'bg-bad' },
  skipped: { label: 'пропущен', dot: 'bg-line' },
}

export const STEP_TYPES: Record<StepType, { label: string; hint: string }> = {
  agent: { label: 'Агент', hint: 'Сессия Claude Code с промптом: разработка, ревью, разбор' },
  command: { label: 'Команда', hint: 'Команда в рабочей копии: тесты, линтер, сборка' },
  approval: { label: 'Решение человека', hint: 'Пауза до вашего «ОК», доработки или отмены' },
  git: { label: 'Git', hint: 'Рабочая копия и ветка, push, merge в целевую ветку' },
  linear: { label: 'Linear', hint: 'Статус задачи, комментарий или ответ в треде' },
  wait_ci: { label: 'Ожидание CI', hint: 'Ждёт результата GitHub Actions по коммиту' },
  wait_reply: { label: 'Ответ в Linear', hint: 'Ждёт нового комментария в задаче' },
  notify: { label: 'Уведомление', hint: 'Запись в журнал прогона и уведомление в OMNEX' },
}

/** Известные исходы шага по типу (для таблицы переходов). */
export const STEP_OUTCOMES: Record<StepType, string[]> = {
  agent: ['done', 'error'],
  command: ['pass', 'fail'],
  approval: ['approved', 'rework', 'cancelled'],
  git: ['ok', 'conflict', 'error'],
  linear: ['ok', 'error'],
  wait_ci: ['success', 'failure', 'skipped', 'timeout'],
  wait_reply: ['replied', 'timeout'],
  notify: ['done'],
}

export const OUTCOME_LABEL: Record<string, string> = {
  done: 'готово', error: 'ошибка', pass: 'прошла', fail: 'упала', approved: 'одобрено', rework: 'на доработку',
  cancelled: 'отменено', ok: 'успешно', conflict: 'конфликт', success: 'успешно', failure: 'упал', skipped: 'пропущен',
  timeout: 'время вышло', replied: 'ответили', accepted: 'принято', changes: 'нужны правки', question: 'вопрос', rejected: 'отклонено',
}

export const FAILURE_OUTCOMES = new Set(['error', 'fail', 'failure', 'conflict', 'timeout', 'rejected'])

export const parseLines = (s: string) => s.split(/[\n,]/).map((x) => x.trim()).filter(Boolean)

/** Секунды Unix → «5 мин» назад. */
export const ago = (ts: number | null | undefined) => {
  if (!ts) return ''
  const s = Math.max(0, Date.now() / 1000 - ts)
  if (s < 60) return 'только что'
  if (s < 3600) return `${Math.floor(s / 60)} мин назад`
  if (s < 86400) return `${Math.floor(s / 3600)} ч назад`
  return new Date(ts * 1000).toLocaleString('ru-RU', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
}

export function span(from: number | null | undefined, to: number | null | undefined) {
  if (!from) return ''
  const s = Math.max(0, Math.round((to || Date.now() / 1000) - from))
  if (s < 60) return `${s} с`
  if (s < 3600) return `${Math.floor(s / 60)} мин`
  const h = Math.floor(s / 3600)
  return h < 48 ? `${h} ч ${Math.floor((s % 3600) / 60)} мин` : `${Math.floor(h / 24)} д`
}

export function parseEnv(s: string): Record<string, string> {
  const out: Record<string, string> = {}
  for (const line of s.split('\n')) {
    const i = line.indexOf('=')
    if (i > 0) out[line.slice(0, i).trim()] = line.slice(i + 1).trim()
  }
  return out
}

export const STEP_DEFAULTS: Record<StepType, Record<string, any>> = {
  agent: { prompt: '', model: '', effort: '', account: null, cwd: 'workspace', access: 'write', session: 'new', stand: false, timeout: 120, guard: '', verdicts: {}, extract: {} },
  command: { run: '', cwd: 'workspace', timeout: 20 },
  approval: { title: 'Проверьте результат', body: '', edit: null, diff: true },
  git: { action: 'prepare', branch: '', base: '', find_existing: false, target: '' },
  linear: { action: 'state', state: '', body: '' },
  wait_ci: { branch: '', sha: '', timeout: 40 },
  wait_reply: { timeout: 168 },
  notify: { text: '', level: 'info' },
}

export function newStep(type: StepType, taken: string[]): Step {
  let n = 1
  while (taken.includes(`${type}_${n}`)) n++
  return { id: `${type}_${n}`, type, title: STEP_TYPES[type].label, when: '', max_visits: 5, on: {}, config: structuredClone(STEP_DEFAULTS[type]) }
}

export function stepOutcomes(step: Step): string[] {
  const out = new Set<string>()
  if (step.type === 'agent') for (const k of Object.keys(step.config.verdicts || {})) out.add(k)
  for (const k of STEP_OUTCOMES[step.type] || []) out.add(k)
  for (const k of Object.keys(step.on || {})) out.add(k)
  return [...out]
}

export function triggerText(s: Scenario) {
  const t = s.trigger
  if (!t) return 'Только ручной запуск'
  const what = t.kind === 'linear_comments' ? 'новые комментарии' : t.states.length ? t.states.join(', ') : 'все статусы'
  const who = t.assignee === 'me' ? 'мои' : 'все'
  const hours = t.hours ? ` · ${t.hours.from}–${t.hours.to}` : ''
  return `Linear ${t.team || '—'}: ${what} · ${who} · каждые ${t.interval} мин${hours}`
}

/** Нужен ли номер задачи Linear при ручном запуске. */
export function usesLinear(s: Scenario) {
  return !!s.trigger || s.steps.some((st) => st.type === 'linear' || st.type === 'wait_reply' || /\{\{\s*issue\./.test(JSON.stringify(st.config)))
}
