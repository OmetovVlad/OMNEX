// Offline browser regression for files the agent sends to the chat (send_files).
// npm run dev, then node scripts/test-sent-files.mjs.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { chromium } from 'playwright-core'

const base = process.env.TEST_ORIGIN || 'http://127.0.0.1:5173'
const SEND = 'mcp__webapp_chat__send_files'
const png = readFileSync(new URL('../../omnex-logo.png', import.meta.url))
const out = 'D:/Projects/claude-web/backend/data/outbox/2026-12-13'
const file = (name, kind, size = 2048) => ({ name, kind, size, path: `${out}/0123abcd-${name}`, source: `D:/Projects/demo/${name}` })
const sent = (id, files, caption) => ({ kind: 'tool', id, name: SEND, input: { paths: files.map(f => f.source), caption },
  result: { text: JSON.stringify({ status: 'sent', files, ...(caption ? { caption } : {}) }), is_error: false } })
const bash = id => ({ kind: 'tool', id, name: 'Bash', input: { command: 'python render.py' }, result: { text: 'ok', is_error: false } })

const browser = await chromium.launch({ channel: process.env.TEST_CHANNEL || 'msedge' })
try {
  for (const mobile of [false, true]) {
    const context = await browser.newContext({ viewport: mobile ? { width: 390, height: 844 } : { width: 1440, height: 1000 }, isMobile: mobile, hasTouch: mobile })
    const page = await context.newPage()
    page.setDefaultTimeout(5000)
    const errors = []
    const requested = { files: [], links: [] }
    page.on('pageerror', error => errors.push(error.message))
    await page.addInitScript(() => localStorage.setItem('theme', 'light'))
    await page.route('**/api/**', route => {
      const url = new URL(route.request().url())
      if (url.pathname === '/api/auth/me') return route.fulfill({ json: { authenticated: false, totp: false } })
      if (url.pathname === '/api/limits/codex') return route.fulfill({ json: { limits: null } })
      if (url.pathname === '/api/jobs') return route.fulfill({ json: { tasks: [], status: { state: 'idle' }, found: true } })
      if (url.pathname === '/api/file') {
        const path = url.searchParams.get('path')
        requested.files.push(path)
        if (path.endsWith('broken.png')) return route.fulfill({ status: 404, json: { detail: 'Файл не найден' } })
        return route.fulfill({ body: png, contentType: 'image/png' })
      }
      if (url.pathname === '/api/download/link') {
        requested.links.push(url.searchParams.get('path'))
        return route.fulfill({ json: { url: '/api/dl/token/report.pdf', name: 'report.pdf', size: 1 } })
      }
      if (url.pathname.startsWith('/api/dl/')) return route.fulfill({ body: '%PDF', contentType: 'application/pdf', headers: { 'Content-Disposition': 'attachment; filename="report.pdf"' } })
      return route.abort() // the rest of the app (addons etc.) is irrelevant here
    })
    await page.goto(base)
    await page.getByRole('button', { name: 'Войти', exact: true }).waitFor()
    const show = async (items, running = false) => page.evaluate(async ({ items, running }) => {
      const { useStore } = await import('/src/store.ts')
      const sid = 'sent-files-test'
      const view = { sid, engine: 'claude', cwd: 'D:/Projects/demo', seq: 0, loaded: true, items,
        prefs: { model: null, mode: 'acceptEdits', effort: null }, state: { running, queued: 0, model: null, started: null } }
      useStore.setState({ auth: 'in', conn: 'online', current: sid, views: { [sid]: view }, engine: 'claude', sessions: [], limits: {} })
    }, { items, running })
    const block = page.locator('[data-sent-files]')
    const until = async (check, message) => {
      for (let i = 0; i < 60; i++) { if (await check()) return; await page.waitForTimeout(100) }
      throw new Error(`Timed out: ${message}`)
    }
    const cdp = mobile ? await context.newCDPSession(page) : null
    const touch = (type, touchPoints) => cdp.send('Input.dispatchTouchEvent', { type, touchPoints })
    const swipe = async (x1, x2, y) => {
      await touch('touchStart', [{ x: x1, y }])
      for (let i = 1; i <= 10; i++) { await touch('touchMove', [{ x: x1 + (x2 - x1) * i / 10, y }]); await page.waitForTimeout(16) }
      await touch('touchEnd', [])
      await page.waitForTimeout(400)
    }
    // Fingers move apart along [ux, uy]. Real pinches are diagonal or vertical and asymmetric: often one finger
    // stays and the other moves, so the gesture centre drifts and the browser may start scrolling.
    const pinch = async (x, y, from, to, [ux, uy] = [1, 0], oneFinger = false) => {
      const points = d => oneFinger
        ? [{ x: x - from * ux, y: y - from * uy, id: 0 }, { x: x + (2 * d - from) * ux, y: y + (2 * d - from) * uy, id: 1 }]
        : [{ x: x - d * ux, y: y - d * uy, id: 0 }, { x: x + d * ux, y: y + d * uy, id: 1 }]
      await touch('touchStart', points(from))
      for (let i = 1; i <= 20; i++) { await touch('touchMove', points(from + (to - from) * i / 20)); await page.waitForTimeout(16) }
      await touch('touchEnd', [])
    }

    // One picture: shown inline right after the collapsed actions, with caption, name, size and download.
    const chart = file('график продаж.png', 'image', 120 * 1024)
    await show([{ kind: 'user', id: 'u', text: 'Пришли график', images: 0 }, bash('b1'), sent('s1', [chart], 'Вот **график**'), { kind: 'text', id: 't', text: 'Готово.' }])
    await block.locator('img').waitFor()
    assert.equal(await page.locator('[data-tool-group]').count(), 1)
    assert.equal(await page.locator('[data-tool-group] [data-sent-files]').count(), 0)
    assert.equal(await block.locator('strong').innerText(), 'график')
    assert.match(await block.innerText(), /график продаж\.png\s*· 120\.0 КБ/)
    assert.equal(requested.files.at(-1), chart.path)
    // A single picture opens the viewer with download, without counter and thumbnails.
    const viewer = page.getByRole('dialog', { name: 'Просмотр картинки' })
    const active = viewer.locator('.lightbox-main .swiper-slide-active')
    await block.locator('img').click()
    await active.locator('img').waitFor()
    await viewer.getByRole('button', { name: 'Скачать' }).waitFor()
    assert.equal(await viewer.locator('.lightbox-thumbs').count(), 0)
    await viewer.getByRole('button', { name: 'Закрыть' }).click()
    await viewer.waitFor({ state: 'detached' })
    if (!mobile) await page.screenshot({ path: '../screenshots/sent-files-image-desktop.png' })

    // Several pictures, a video, audio and documents in one call; broken image degrades gracefully.
    const pics = [file('a.png', 'image'), file('b.jpg', 'image'), file('broken.png', 'image')]
    const files = [...pics, file('ролик.mp4', 'video', 5 * 1024 ** 2), file('voice.mp3', 'audio'), file('report.pdf', 'file', 300 * 1024)]
    await show([sent('s2', files)])
    const gallery = block.locator('[data-gallery]')
    const counter = gallery.getByText(/^\d \/ 3$/)
    const thumbs = gallery.locator('.gallery-thumbs .swiper-slide')
    await gallery.getByText('Не удалось загрузить: broken.png').waitFor({ state: 'attached' })
    await gallery.locator('.gallery-main .swiper-slide-active img').waitFor()
    assert.equal(await counter.innerText(), '1 / 3')
    assert.equal(await thumbs.count(), 3)
    // slide and thumbnail share one download (request count is doubled by StrictMode in dev)
    const sources = await gallery.locator('img[alt="a.png"]').evaluateAll(els => els.map(el => el.src))
    assert.equal(sources.length, 2)
    assert.equal(new Set(sources).size, 1)
    assert.equal(requested.files.filter(p => p.endsWith('.mp4') || p.endsWith('.mp3')).length, 0) // media loads on demand
    if (mobile) {
      await gallery.locator('.gallery-main').scrollIntoViewIfNeeded()
      const g = await gallery.locator('.gallery-main').boundingBox()
      await swipe(g.x + g.width * 0.8, g.x + g.width * 0.2, g.y + g.height / 2)
    } else await gallery.getByRole('button', { name: 'Следующая картинка' }).click()
    await until(async () => await counter.innerText() === '2 / 3', 'gallery moves to the next picture')
    assert.match(await gallery.innerText(), /b\.jpg\s*· 2\.0 КБ/) // footer follows the active picture
    await thumbs.nth(2).click()
    await until(async () => await counter.innerText() === '3 / 3', 'thumbnail selects its picture')
    assert.match(await gallery.innerText(), /broken\.png\s*· 2\.0 КБ/)
    await thumbs.nth(1).click()
    await until(async () => await counter.innerText() === '2 / 3', 'thumbnail selects its picture')
    await gallery.scrollIntoViewIfNeeded()
    // after the slide transition the active picture sits exactly in the frame and is centered
    await until(async () => {
      const [frame, slide, img] = await Promise.all(['.gallery-main', '.gallery-main .swiper-slide-active', '.gallery-main .swiper-slide-active img'].map(q => gallery.page().locator(q).first().boundingBox()))
      return Math.abs(slide.x - frame.x) < 1 && Math.abs(img.x + img.width / 2 - (frame.x + frame.width / 2)) < 2
    }, 'active gallery slide settles in the frame')
    await page.screenshot({ path: `../screenshots/sent-files-gallery-${mobile ? 'mobile' : 'desktop'}.png` })

    // The viewer opens at the clicked picture; zoom works with pinch (phone) or buttons, wheel and double click.
    await gallery.locator('.gallery-main .swiper-slide-active img').click()
    await active.locator('img').waitFor()
    await until(async () => /2 \/ 3 · b\.jpg/.test(await viewer.innerText()), 'viewer opens at the clicked picture')
    assert.equal(await viewer.locator('.lightbox-thumbs .swiper-slide').count(), 3)
    const scale = () => active.locator('img').evaluate(el => Number((el.style.transform.match(/scale\(([\d.]+)\)/) || [0, 1])[1]))
    if (mobile) {
      const b = await active.boundingBox()
      const cx = b.x + b.width / 2, cy = b.y + b.height / 3
      await page.evaluate(() => { window.cancels = 0; addEventListener('pointercancel', () => window.cancels++, true) })
      const cancels = () => page.evaluate(() => window.cancels)
      // The browser must never take a gesture over the viewer: a vertical move used to end in pointercancel,
      // which stopped pinch zoom after a small step on real phones.
      await touch('touchStart', [{ x: cx, y: cy, id: 0 }])
      for (let i = 1; i <= 10; i++) { await touch('touchMove', [{ x: cx, y: cy + i * 15, id: 0 }]); await page.waitForTimeout(16) }
      await touch('touchEnd', [])
      assert.equal(await cancels(), 0, 'a vertical swipe over the viewer stays with the viewer')
      // Like a real hand: the first finger lands and drifts a little before the second one touches,
      // then the fingers spread diagonally. One continuous pinch must reach a big zoom.
      await touch('touchStart', [{ x: cx, y: cy, id: 0 }])
      for (let i = 1; i <= 4; i++) { await touch('touchMove', [{ x: cx, y: cy + i * 8, id: 0 }]); await page.waitForTimeout(16) }
      for (let i = 0; i <= 20; i++) {
        const d = 60 + i * 12
        await touch(i ? 'touchMove' : 'touchStart', [{ x: cx, y: cy + 32, id: 0 }, { x: cx + d * 0.6, y: cy + 32 + d * 0.8, id: 1 }])
        await page.waitForTimeout(16)
      }
      await touch('touchEnd', [])
      await page.waitForTimeout(400)
      const reached = await scale()
      assert.ok(reached > 3, `one pinch zooms in continuously (scale ${reached}, pointercancel ${await cancels()})`)
      // One finger moves the zoomed picture around and does not flip the slide.
      const shift = () => active.locator('.swiper-zoom-container').evaluate(el => el.style.transform)
      const before = await shift()
      await touch('touchStart', [{ x: cx, y: cy + 120, id: 0 }])
      for (let i = 1; i <= 10; i++) { await touch('touchMove', [{ x: cx - i * 12, y: cy + 120 - i * 8, id: 0 }]); await page.waitForTimeout(16) }
      await touch('touchEnd', [])
      await until(async () => await shift() !== before, 'one finger pans the zoomed picture')
      assert.match(await viewer.innerText(), /2 \/ 3 · b\.jpg/)
      assert.equal(await cancels(), 0)
      for (let i = 0; i < 6 && await scale() > 1; i++) await viewer.getByRole('button', { name: 'Уменьшить' }).click()
      await until(async () => await scale() === 1, 'zoom out returns to 100%')
      await pinch(b.x + b.width / 2, b.y + b.height / 2, 30, 150, [0, 1]) // vertical
      await until(async () => await scale() > 3, 'one vertical pinch zooms in continuously')
      await page.screenshot({ path: '../screenshots/sent-files-zoom-mobile.png' })
      for (let i = 0; i < 6 && await scale() > 1; i++) await viewer.getByRole('button', { name: 'Уменьшить' }).click()
      await until(async () => await scale() === 1, 'zoom out returns to 100%')
      const v = await active.boundingBox()
      await swipe(v.x + v.width * 0.8, v.x + v.width * 0.2, v.y + v.height / 2)
    } else {
      await viewer.getByRole('button', { name: 'Увеличить' }).click()
      await until(async () => Math.abs(await scale() - 1.6) < 0.01, '+ zooms to 160%')
      assert.match(await viewer.innerText(), /160%/)
      await viewer.getByRole('button', { name: 'Уменьшить' }).click()
      await until(async () => await scale() === 1, '− returns to 100%')
      const img = await active.locator('img').boundingBox()
      await page.mouse.move(img.x + img.width / 2, img.y + img.height / 2)
      await page.mouse.wheel(0, -400)
      await until(async () => await scale() > 1.5, 'wheel zooms in')
      await page.screenshot({ path: '../screenshots/sent-files-zoom-desktop.png' })
      await page.keyboard.press('0')
      await until(async () => await scale() === 1, '0 resets zoom')
      // Like a person: locator.dblclick() would scroll the 5x image into view and shift the slider.
      await page.mouse.dblclick(img.x + img.width / 2, img.y + img.height / 2)
      await until(async () => await scale() === 5, 'double click zooms to the maximum')
      await page.waitForTimeout(400) // Swiper treats any two clicks within 300 ms as a double tap
      await page.mouse.dblclick(img.x + img.width / 2, img.y + img.height / 2)
      await until(async () => await scale() === 1, 'second double click resets zoom')
      await page.keyboard.press('ArrowRight')
    }
    await until(async () => /3 \/ 3 · broken\.png/.test(await viewer.innerText()), 'viewer moves to the next picture')
    await viewer.getByText('Не удалось загрузить: broken.png').waitFor()
    await viewer.locator('.lightbox-thumbs .swiper-slide').first().click()
    await until(async () => /1 \/ 3 · a\.png/.test(await viewer.innerText()), 'viewer thumbnail selects its picture')
    if (mobile) await viewer.getByRole('button', { name: 'Закрыть' }).click()
    else {
      const area = await viewer.locator('.lightbox-main').boundingBox()
      await until(async () => (await active.locator('img').boundingBox()).x > area.x + 90, 'slide transition finished')
      await page.mouse.click(area.x + 90, area.y + area.height / 2) // empty space around the picture
    }
    await viewer.waitFor({ state: 'detached' })

    await block.getByRole('button', { name: 'Смотреть видео' }).waitFor()
    await block.getByRole('button', { name: 'Слушать' }).waitFor()
    const card = block.getByText('report.pdf', { exact: true })
    await card.waitFor()
    const download = page.waitForEvent('download')
    await block.getByRole('button', { name: 'Скачать report.pdf' }).last().click()
    assert.equal((await download).suggestedFilename(), 'report.pdf')
    assert.equal(requested.links.at(-1), files.at(-1).path)
    await block.getByRole('button', { name: 'Слушать' }).click()
    await block.locator('audio').waitFor()
    assert.ok(requested.files.some(p => p.endsWith('voice.mp3')))
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth))
    await page.screenshot({ path: `../screenshots/sent-files-${mobile ? 'mobile' : 'desktop'}.png`, fullPage: true })

    // While the tool runs and when it fails.
    await show([{ ...sent('s3', [chart]), input: { paths: ['a', 'b'] }, result: null }], true)
    await page.getByText('Отправляю 2 файла…').waitFor()
    await show([{ ...sent('s4', [chart]), result: { text: JSON.stringify({ error: 'Файл не найден: D:/x.png' }), is_error: true } }])
    await page.getByText('Не удалось отправить файлы: Файл не найден: D:/x.png').waitFor()

    assert.deepEqual(errors, [])
    console.log(`${mobile ? 'Mobile' : 'Desktop'}: inline image, swiper gallery with thumbnails, zoomable viewer, players, file card, download, pending and error passed`)
    await context.close()
  }
} finally {
  await browser.close()
}
