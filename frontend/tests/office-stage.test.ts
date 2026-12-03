// Очередь переходов карты офиса. Запуск: node --test frontend/tests/office-stage.test.ts
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { MIN_DWELL, WALK_TIMEOUT, settleStage, stepStages, type Stages } from '../src/lib/office-stage.ts'

type E = { id: string; zone: string; note?: string }
const at = (zone: string, note?: string): E => ({ id: 'a', zone, note })

test('первое появление — сразу на месте', () => {
  const st: Stages<E> = new Map()
  assert.equal(stepStages(st, [at('desk')], 0).shown[0].zone, 'desk')
})

test('пока идёт, не разворачивается; после прихода стоит MIN_DWELL и идёт к последней цели', () => {
  const st: Stages<E> = new Map()
  stepStages(st, [at('desk')], 0)
  assert.equal(stepStages(st, [at('meeting')], 100).shown[0].zone, 'meeting') // пошёл
  // по дороге два переключения — карта их не показывает
  assert.equal(stepStages(st, [at('library')], 500).shown[0].zone, 'meeting')
  const r = stepStages(st, [at('terminal')], 900)
  assert.equal(r.shown[0].zone, 'meeting')
  assert.equal(r.wake, 100 + WALK_TIMEOUT) // ждём конца ходьбы
  assert.equal(settleStage(st, 'a', 3000), true) // дошёл, впереди ещё переход
  assert.equal(stepStages(st, [at('terminal')], 3000 + MIN_DWELL - 1).shown[0].zone, 'meeting') // стоит
  assert.equal(stepStages(st, [at('terminal')], 3000 + MIN_DWELL).shown[0].zone, 'terminal') // промежуточный library пропущен
})

test('вернулся в ту же зону до перехода — никуда не идёт, подпись свежая', () => {
  const st: Stages<E> = new Map()
  stepStages(st, [at('desk', 'думает')], 0)
  stepStages(st, [at('meeting')], 10)
  settleStage(st, 'a', 1000)
  stepStages(st, [at('desk')], 1200) // пока стоит, событие ушло обратно…
  const r = stepStages(st, [at('meeting', 'планирует')], 1300) // …и вернулось
  assert.equal(r.shown[0].zone, 'meeting')
  assert.equal(r.shown[0].note, 'планирует')
  assert.equal(r.wake, Infinity)
})

test('без сигнала о приходе не застревает навсегда', () => {
  const st: Stages<E> = new Map()
  stepStages(st, [at('desk')], 0)
  stepStages(st, [at('web')], 0)
  assert.equal(stepStages(st, [at('lounge')], WALK_TIMEOUT).shown[0].zone, 'web')
  assert.equal(stepStages(st, [at('lounge')], WALK_TIMEOUT + 1).shown[0].zone, 'lounge')
})

test('ушедшие агенты удаляются', () => {
  const st: Stages<E> = new Map()
  stepStages(st, [at('desk')], 0)
  stepStages(st, [], 1)
  assert.equal(st.size, 0)
})
