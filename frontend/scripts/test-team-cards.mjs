// Pure regressions for the orchestrator assignment cards. No browser, server, credentials or agent calls.
import assert from 'node:assert/strict'
import { assignCards, isInterrupted, isPastCard, parseTeam } from '../src/lib/team-tools.ts'

const ok = (value) => ({ text: typeof value === 'string' ? value : JSON.stringify(value), is_error: false })
const fail = (text) => ({ text, is_error: true })
const node = (prompt, extra = {}) => ({ id: 'n1', source: 'team', status: 'running', started: 1, prompt, ...extra })
const first = { tasks: [{ title: 'Создать one.txt', prompt: 'Создай one.txt', worker: 'w1' }] }
const done = ok({ results: [{ id: 'n1', worker: 'w1', title: 'Создать one.txt', status: 'completed', report: 'Готово' }] })

// свежая карточка: узел занят её же задачей
const [fresh] = assignCards({ input: first, result: done }, [node('Создай one.txt')])
assert.deepEqual([fresh.nodeId, fresh.title, fresh.status, fresh.result], ['n1', 'Создать one.txt', 'completed', { text: 'Готово', is_error: false }])
assert.equal(isPastCard(node('Создай one.txt'), fresh.prompt), false)
assert.equal(isPastCard(node('x'.repeat(8000)), 'x'.repeat(9000)), false)

// прошлая карточка: тот же узел получил доработку, карточка хранит своё
const reused = node('Доработай one.txt', { summary: 'Доработано' })
const [past] = assignCards({ input: first, result: done }, [reused])
assert.equal(isPastCard(reused, past.prompt), true)
assert.deepEqual([past.title, past.status, past.result.text], ['Создать one.txt', 'completed', 'Готово'])
for (const status of ['failed', 'stopped']) {
  const [card] = assignCards({ input: first, result: ok({ results: [{ id: 'n1', status }] }) }, [reused])
  assert.deepEqual([card.status, card.result.is_error], [status, true])
}
// обычные субагенты и карточки без своего текста не бывают прошлыми
assert.equal(isPastCard(node('другое', { source: null }), 'Создай one.txt'), false)
assert.equal(isPastCard(node('другое', { source: 'delegation' }), 'Создай one.txt'), false)
assert.equal(isPastCard(node('другое'), undefined), false)
assert.equal(isPastCard(undefined, 'Создай one.txt'), false)

// прерванный вызов
const interrupted = fail("The user doesn't want to proceed with this tool use. The tool use was rejected (eg. …)")
assert.equal(isInterrupted(interrupted), true)
const [withNode] = assignCards({ input: first, result: interrupted }, [node('Создай one.txt', { status: 'stopped' })])
assert.deepEqual([withNode.nodeId, withNode.result], ['n1', null])
const [without] = assignCards({ input: first, result: interrupted }, [reused])
assert.deepEqual([without.nodeId, without.status, without.result], [undefined, 'stopped', null])
assert.equal(assignCards({ input: first, result: null, cancelled: true }, [])[0].status, 'stopped')

// настоящие ошибки остаются обычной карточкой инструмента
assert.equal(assignCards({ input: first, result: ok({ error: 'Нет такого исполнителя' }) }, []), null)
assert.equal(assignCards({ input: first, result: fail('{"error":"Занят"}') }, []), null)
assert.equal(assignCards({ input: first, result: fail('Неизвестная модель foo') }, []), null)

// ответ ещё не пришёл; задачи ещё передаются
assert.equal(parseTeam(null), null)
const [waiting] = assignCards({ input: first, result: null }, [node('Создай one.txt')])
assert.deepEqual([waiting.nodeId, waiting.status, waiting.result], ['n1', null, null])
assert.equal(assignCards({ input: {}, result: null }, []), null)
assert.equal(assignCards({ input: { tasks: [null] }, result: null }, [])[0].nodeId, undefined)

console.log('Team cards: fresh, reused executor, interrupted call, errors and pending answer passed')
