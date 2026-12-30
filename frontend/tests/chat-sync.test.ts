import { test } from 'node:test'
import assert from 'node:assert/strict'
import { applyItemTokens, mergeHistoryItems, readSnapshotCache } from '../src/lib/chat-sync.ts'

const text = (id: string) => ({ kind: 'text' as const, id, text: 'ответ' })
const perm = (id: string, token = '') => ({
  kind: 'permission' as const, id, token, tool: 'Bash', input: {}, tool_use_id: null,
  title: null, reason: null, description: null, can_always: false, state: 'pending' as const,
})
const cache = (over: Record<string, unknown> = {}) => readSnapshotCache({
  baseCount: 0, baseVersion: '', version: 'v1', previous: 'p1', tokens: {}, ...over,
})!

test('склейка берёт подтверждённый префикс и суффикс; при промахе базы — только суффикс', () => {
  const base = [text('t1'), perm('cached-permission:1')]
  const merged = mergeHistoryItems(base, 2, [text('t3')])
  assert.deepEqual(merged.map((i) => i.id), ['t1', 'cached-permission:1', 't3'])
  assert.equal(mergeHistoryItems(null, 2, [text('s')]).length, 1) // базы нет — суффикс и есть история
  assert.equal(mergeHistoryItems([text('b1')], 0, [text('s')]).length, 1) // нулевая база не склеивается
})

test('два разрешения с составными id восстанавливаются по своим позициям, вход не мутируется', () => {
  const items = [text('t1'), perm('cached-permission:1'), perm('plain'), perm('cached-permission:3')]
  const original = structuredClone(items)
  const out = applyItemTokens(items,
    { 'req-tok-a-7': 'tok-a', 'req-tok-b-9': 'tok-b', 'perm-1': 'old' },
    { '1': 'req-tok-a-7', '3': 'req-tok-b-9' }, 4)
  assert.equal(out[1].id, 'req-tok-a-7')
  assert.equal(out[1].token, 'tok-a')
  assert.equal(out[3].id, 'req-tok-b-9')
  assert.equal(out[3].token, 'tok-b')
  assert.equal(out[0], items[0]) // обычные элементы — те же ссылки
  assert.deepEqual(items, original) // входные данные не мутируются
})

test('маркер с чужим номером позиции и ключ вне baseCount остаются маркерами', () => {
  const items = [perm('cached-permission:2')]
  // номер маркера не совпадает с позицией 0
  assert.equal(applyItemTokens(items, { 'real-id': 'tok' }, { '2': 'real-id' }, 1)[0].id, 'cached-permission:2')
  // ключ карты лежит за пределами baseCount — числу верить нельзя
  const items2 = [perm('cached-permission:0'), perm('cached-permission:1')]
  const out = applyItemTokens(items2, { 'real-0': 'tok-0' }, { '0': 'real-0', '5': 'чужой' }, 1)
  assert.equal(out[0].id, 'real-0')
  assert.equal(out[0].token, 'tok-0')
  assert.equal(out[1].id, 'cached-permission:1')
})

test('старый сервер без permissionIds: маркеры и старые id работают как раньше', () => {
  // блок без поля permissionIds читается с пустой картой
  assert.deepEqual(cache().permissionIds, {})
  const items = [perm('cached-permission:0'), perm('perm-1'), text('t1')]
  const withOldIds = applyItemTokens(items, { 'perm-1': 'tok-old' })
  assert.equal(withOldIds[1].token, 'tok-old') // совместимость со старыми id
  assert.equal(withOldIds[0].id, 'cached-permission:0') // маркер сохранён — store запросит полный снимок
  const noMaps = applyItemTokens(items, {}, {})
  assert.equal(noMaps, items) // обе карты пусты — быстрый выход тем же массивом
})