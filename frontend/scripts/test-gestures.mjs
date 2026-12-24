// Жесты на телефоне: node scripts/test-gestures.mjs <token> <порт> <sid>
import { chromium } from 'playwright-core'
const [token, port, sid] = process.argv.slice(2)
const b = await chromium.launch({ channel: process.env.TEST_CHANNEL || 'msedge' })
const c = await b.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true })
await c.addInitScript((t) => sessionStorage.setItem('token', t), token)
const p = await c.newPage()
const cdp = await c.newCDPSession(p)
const swipe = async (x, y1, y2, steps = 12) => {
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y: y1 }] })
  for (let i = 1; i <= steps; i++) {
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x, y: y1 + ((y2 - y1) * i) / steps }] })
    await p.waitForTimeout(16)
  }
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
}
await p.goto(`http://127.0.0.1:${port}/#/s/${sid}`)
await p.waitForTimeout(4000)

// 1) шторка выбора модели: открыть, потянуть за язычок вниз
await p.locator('button').filter({ hasText: /Opus|По умолчанию/ }).last().click()
await p.waitForTimeout(400)
const open1 = await p.getByText('Уровень размышления').first().isVisible()
const handle = await p.locator('.touch-none.cursor-grab').boundingBox()
const locked1 = await p.evaluate(() => document.documentElement.classList.contains('scroll-locked'))
await swipe(handle.x + handle.width / 2, handle.y + 5, handle.y + 200)
await p.waitForTimeout(500)
const open2 = await p.getByText('Уровень размышления').first().isVisible().catch(() => false)
console.log('шторка: открыта', open1, '| фон заблокирован', locked1, '| после свайпа вниз открыта', open2)

// короткий свайп — шторка должна вернуться на место
await p.locator('button').filter({ hasText: /Opus|По умолчанию/ }).last().click()
await p.waitForTimeout(400)
const h2 = await p.locator('.touch-none.cursor-grab').boundingBox()
await swipe(h2.x + h2.width / 2, h2.y + 5, h2.y + 40, 20)
await p.waitForTimeout(400)
console.log('короткий свайп: шторка осталась', await p.getByText('Уровень размышления').first().isVisible())
await p.mouse.click(195, 100)
await p.waitForTimeout(400)

// 2) левая панель: фон заблокирован, сама панель прокручивается
const chatBefore = await p.evaluate(() => document.querySelector('.chat-scroll')?.scrollTop)
await p.locator('header button').first().click()
await p.waitForTimeout(500)
const locked2 = await p.evaluate(() => document.documentElement.classList.contains('scroll-locked'))
await swipe(150, 700, 250)
await p.waitForTimeout(600)
const navTop = await p.evaluate(() => document.querySelector('.drawer-scroll')?.scrollTop)
const chatAfter = await p.evaluate(() => document.querySelector('.chat-scroll')?.scrollTop)
console.log('панель: фон заблокирован', locked2, '| панель прокрутилась на', navTop, 'px | чат сдвинулся на', Math.abs((chatAfter ?? 0) - (chatBefore ?? 0)), 'px')
await b.close()
