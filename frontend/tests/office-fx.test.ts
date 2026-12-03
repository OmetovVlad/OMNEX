// Свет суток на карте офиса. Запуск: node --test frontend/tests/office-fx.test.ts
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { skyColor, sunAt } from '../src/lib/office-fx.ts'

test('полдень — день, без заката и ночи', () => {
  const s = sunAt(13)
  assert.ok(s.day > 0.99 && s.dusk < 0.01 && s.night < 0.01)
})

test('глубокая ночь — только ночь', () => {
  for (const h of [0, 2, 23.5]) {
    const s = sunAt(h)
    assert.ok(s.day < 0.01 && s.night > 0.9, `час ${h}`)
  }
})

test('рассвет и закат тёплые, переход плавный', () => {
  assert.ok(sunAt(6.8).dusk > 0.95)
  assert.ok(sunAt(19.2).dusk > 0.95)
  for (let h = 0; h < 24; h += 0.25) {
    const a = sunAt(h), b = sunAt(h + 0.25)
    assert.ok(Math.abs(a.day - b.day) < 0.15 && Math.abs(a.night - b.night) < 0.2, `скачок около ${h}`)
  }
})

test('ночью небо в окнах не трогаем, днём — почти полностью', () => {
  assert.ok(skyColor(0.5, sunAt(2)).k < 0.02)
  assert.ok(skyColor(0.5, sunAt(13)).k > 0.85)
})
