import assert from 'node:assert/strict'
import { clampSize, normalizePanelSizes, PANEL_SPECS, resizedValue } from '../src/lib/layout.ts'
import { markdownUrl } from '../src/lib/markdown-paths.ts'

assert.equal(clampSize(900, { min: 200, max: 600 }), 600)
assert.equal(clampSize(100, { min: 200, max: 600 }), 200)
assert.equal(clampSize(NaN, { min: 200, max: 600 }), 200)
assert.equal(clampSize(400, { min: 200, max: 100 }), 200)
assert.deepEqual(normalizePanelSizes(null), Object.fromEntries(Object.entries(PANEL_SPECS).map(([key, s]) => [key, s.default])))
assert.equal(normalizePanelSizes({ sidebar: 'wide', filePreview: 99999 }).sidebar, 290)
assert.equal(normalizePanelSizes({ sidebar: 'wide', filePreview: 99999 }).filePreview, 1600)
assert.equal(resizedValue(420, -80, -1, 1, { min: 260, max: 800 }), 500)
assert.equal(resizedValue(1000, 80, 1, 2, { min: 620, max: 1200 }), 1160)
assert.equal(resizedValue(420, -9999, 1, 1, { min: 260, max: 800 }), 260)

const doc = 'D:\\Проекты\\notes\\README.md'
assert.deepEqual(markdownUrl('./image%20one.png', doc), { url: 'D:\\Проекты\\notes\\image one.png', local: true })
assert.deepEqual(markdownUrl('../example.ts', doc), { url: 'D:\\Проекты\\example.ts', local: true })
assert.deepEqual(markdownUrl('file%23one.md', doc), { url: 'D:\\Проекты\\notes\\file#one.md', local: true })
assert.deepEqual(markdownUrl('../docs/a.md#title', doc), { url: 'D:\\Проекты\\docs\\a.md', local: true })
assert.deepEqual(markdownUrl('photo.png', '\\\\server\\share\\docs\\a.md'), { url: '\\\\server\\share\\docs\\photo.png', local: true })
assert.deepEqual(markdownUrl('photo.png', '/home/user/a.md'), { url: '/home/user/photo.png', local: true })
assert.deepEqual(markdownUrl('#title', doc), { url: '#title', local: false })
assert.deepEqual(markdownUrl('https://example.com/image.png', doc), { url: 'https://example.com/image.png', local: false })
assert.deepEqual(markdownUrl('//example.com/image.png', doc), { url: '//example.com/image.png', local: false })
assert.deepEqual(markdownUrl('javascript:alert(1)', doc), { url: 'javascript:alert(1)', local: false })
assert.deepEqual(markdownUrl('./image.png'), { url: './image.png', local: false })
assert.deepEqual(markdownUrl('D:/%D0%9F%D1%80%D0%BE%D0%B5%D0%BA%D1%82/%D0%9E%D1%82%D1%87%D1%91%D1%82%201.md'), { url: 'D:/Проект/Отчёт 1.md', local: true })
assert.deepEqual(markdownUrl('D:/report%25.md'), { url: 'D:/report%.md', local: true })
assert.deepEqual(markdownUrl('D:/report%.md'), { url: 'D:/report%.md', local: true })
console.log('Layout: size limits, saved preferences, resize direction, centered dialogs and local Markdown assets passed')
