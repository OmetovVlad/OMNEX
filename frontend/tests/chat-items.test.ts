import { test } from 'node:test'
import assert from 'node:assert/strict'
import { groupChatItems } from '../src/lib/chat-items.ts'
import type { Item } from '../src/types.ts'

const xml = (id = 'a', decision = 'DONT_NOTIFY', message = 'Всё работает') =>
  `<heartbeat> <automation_id>${id}</automation_id>\n<decision>${decision}</decision> <message>${message}</message> </heartbeat>`
const answer = (id: string, text = xml()) => ({ id, kind: 'text' as const, text })
const tool = (id: string) => ({
  id, kind: 'tool' as const, name: 'Shell', input: {}, result: { text: 'ok', is_error: false },
})
const prompt = { id: 'prompt', kind: 'user' as const, text: 'Проверь сайт', images: 0 }

test('11 проверок одной задачи сворачиваются вместе с действиями до пагинации', () => {
  const items = Array.from({ length: 11 }, (_, i) => {
    const turnId = String(i)
    return [
      { ...prompt, turnId, id: 'p' + i },
      { ...tool('t' + i), turnId },
      { ...answer('a' + i), turnId, timestamp: 100000 + i },
    ]
  }).flat()
  const original = structuredClone(items)
  const entries = groupChatItems(items, 'codex')
  assert.equal(entries.length, 1)
  const [group] = entries
  assert.ok(group.kind === 'checks')
  assert.equal(group.runs.length, 11)
  assert.equal(group.runs[10].prompt?.text, prompt.text)
  assert.equal(group.runs[10].steps[0].id, 't10')
  assert.equal(group.runs[10].answer.timestamp, 100010)
  assert.equal(group.runs[10].answer.text, 'Всё работает')
  assert.deepEqual(items, original)
})

test('смена задачи, обычные реплики и уведомления разделяют группы', () => {
  const message = '**Ошибка**\n\nВремя < 5 с & статус 401'
  const entries = groupChatItems([
    answer('1'), answer('2', xml('b')), prompt, answer('3'),
    { ...answer('alert', xml('a', 'NOTIFY', message)), engine: 'codex' },
    answer('4'), answer('chat', 'Готово'), answer('5'),
  ], 'codex')
  assert.deepEqual(entries.map(e => e.kind), ['checks', 'checks', 'user', 'checks', 'text', 'checks', 'text', 'checks'])
  assert.ok(entries[4].kind === 'text' && entries[4].scheduled)
  assert.equal(entries[4].text, message)
})

test('задание помечается и при промежуточном ответе, сообщение остаётся на месте', () => {
  const turnId = 'alert'
  const entries = groupChatItems([
    { ...prompt, turnId }, { ...answer('status', 'Проверяю'), turnId },
    { ...tool('check'), turnId },
    { ...answer('alert', xml('a', 'NOTIFY', '<![CDATA[**Ошибка**: x < 5]]>')), turnId },
  ], 'codex')
  assert.deepEqual(entries.map(e => e.kind), ['user', 'text', 'tools', 'text'])
  assert.ok(entries[0].kind === 'user' && entries[0].scheduled)
  assert.ok(entries[3].kind === 'text' && !entries[3].scheduled)
  assert.equal(entries[3].text, '**Ошибка**: x < 5')
})

test('проверка не забирает соседнее сообщение, фото, черновик или запрос другому агенту', () => {
  const turnId = 'check'
  const users: Item[] = [
    { ...prompt, turnId: 'earlier' }, { ...prompt, turnId, images: 1 }, { ...prompt, turnId, pending: true },
    { ...prompt, turnId, cancelled: true }, { ...prompt, turnId, engine: 'claude' },
  ]
  for (const user of users) {
    const [visible, group] = groupChatItems([user, { ...answer('a'), turnId }], 'codex')
    assert.ok(visible.kind === 'user' && visible.id === user.id)
    assert.ok(group.kind === 'checks' && !group.runs[0].prompt)
  }
})

test('в общем чате форматируются только завершённые ответы Codex, примеры XML остаются целыми', () => {
  const examples: Item[] = [
    { ...prompt, text: xml() },
    { ...answer('claude'), engine: 'claude' },
    { ...answer('stream'), streaming: true },
    answer('quote', 'Пример: ' + xml()), answer('code', '```xml\n' + xml() + '\n```'),
    answer('bad', xml().slice(0, -1)), answer('unknown', xml('a', 'ERROR')),
    answer('two', xml() + xml()),
  ]
  assert.deepEqual(groupChatItems(examples, 'codex'), examples)
  assert.deepEqual(groupChatItems([answer('a')], 'claude'), [answer('a')])
  const [entry] = groupChatItems([{ ...answer('cx'), engine: 'codex' }], 'claude')
  assert.equal(entry.kind, 'checks')
})

test('не скрывает ошибки, активные вызовы, вложения и действия соседнего хода', () => {
  const failed = { ...tool('failed'), result: { text: 'Ошибка', is_error: true } }
  const pending = { ...tool('pending'), result: null }
  const file = { ...tool('file'), name: 'mcp__webapp_chat__send_files' }
  for (const step of [failed, pending, file, { ...tool('other'), turnId: 'earlier' }]) {
    const entries = groupChatItems([answer('1'), step, answer('2')], 'codex')
    assert.deepEqual(entries.map(e => e.kind), ['checks', step === file ? 'tool' : 'tools', 'checks'])
  }
})

test('в сохранённых чатах строка результата остаётся внутри своей проверки', () => {
  const result: Item = { kind: 'result', id: 'r', is_error: false, subtype: 'success',
    duration_ms: 1000, num_turns: 1, usage: null, errors: null }
  const entries = groupChatItems([tool('t'), answer('a'), result, answer('b')], 'codex')
  assert.equal(entries.length, 1)
  const [group] = entries
  assert.ok(group.kind === 'checks')
  assert.equal(group.runs[0].result, result)
  assert.equal(group.runs[1].result, undefined)
  const error = { ...result, errors: ['Ошибка'] }
  assert.deepEqual(groupChatItems([answer('a'), error], 'codex').at(-1), error)
})
