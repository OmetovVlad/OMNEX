/**
 * Очередь переходов на карте офиса. Реальная работа агента не ждёт карту: здесь только то,
 * что видно. Пока человечек идёт в зону, новые события не разворачивают его на полпути.
 * Дойдя, он стоит там хотя бы MIN_DWELL и потом идёт к последнему актуальному месту;
 * промежуточные быстрые переключения пропускаются, поэтому отставание не копится.
 * Внутри той же зоны подпись и состояние обновляются сразу.
 */

/** Сколько персонаж стоит в зоне после прихода, прежде чем идти дальше, мс. */
export const MIN_DWELL = 1500
/** Страховка: если конец ходьбы так и не пришёл (вкладка скрыта, карта не нарисована), мс. */
export const WALK_TIMEOUT = 14000

type Item = { id: string; zone: string }
export type Stage<T extends Item> = { shown: T; pending: T | null; walking: boolean; readyAt: number; deadline: number }
export type Stages<T extends Item> = Map<string, Stage<T>>

/**
 * Свести живые данные к показываемым. Меняет stages на месте.
 * Возвращает показываемые сущности (в порядке живых) и время, когда пересчитать снова.
 */
export function stepStages<T extends Item>(stages: Stages<T>, live: T[], now: number): { shown: T[]; wake: number } {
  const seen = new Set<string>()
  for (const e of live) {
    seen.add(e.id)
    const st = stages.get(e.id)
    if (!st) { stages.set(e.id, { shown: e, pending: null, walking: false, readyAt: 0, deadline: 0 }); continue }
    if (e.zone === st.shown.zone) { st.shown = e; st.pending = null }
    else st.pending = e
  }
  for (const id of [...stages.keys()]) if (!seen.has(id)) stages.delete(id)
  let wake = Infinity
  for (const st of stages.values()) {
    if (st.walking && now > st.deadline) { st.walking = false; st.readyAt = now }
    if (!st.pending) continue
    if (!st.walking && now >= st.readyAt) {
      st.shown = st.pending
      st.pending = null
      st.walking = true
      st.deadline = now + WALK_TIMEOUT
    } else wake = Math.min(wake, st.walking ? st.deadline : st.readyAt)
  }
  return { shown: live.map((e) => stages.get(e.id)?.shown ?? e), wake }
}

/** Персонаж дошёл: отсчитываем время стоянки. true — если его ждёт следующий переход. */
export function settleStage<T extends Item>(stages: Stages<T>, id: string, now: number): boolean {
  const st = stages.get(id)
  if (!st || !st.walking) return false
  st.walking = false
  st.readyAt = now + MIN_DWELL
  return st.pending !== null
}
