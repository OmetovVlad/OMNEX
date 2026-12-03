// Вёрстка с безопасными зонами iPhone (как их задаёт Telegram): node scripts/shot-safe.mjs <token> <порт> <папка> <sid>
import { chromium } from 'playwright-core'
const [token, port, out, sid] = process.argv.slice(2)
const b = await chromium.launch({ channel: 'msedge' })
const c = await b.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true })
await c.addInitScript((t) => {
  sessionStorage.setItem('token', t)
  localStorage.setItem('theme', 'light')
  // имитация Telegram на iPhone: полоска «домой» снизу
  document.documentElement.style.setProperty('--tg-safe-area-inset-bottom', '34px')
}, token)
const p = await c.newPage()
await p.goto(`http://127.0.0.1:${port}/#/s/${sid}`)
await p.waitForTimeout(4000)
// Telegram-скрипт вне Telegram обнуляет свои переменные — задаём имитацию после загрузки
await p.evaluate(() => document.documentElement.style.setProperty('--tg-safe-area-inset-bottom', '34px'))
await p.waitForTimeout(300)
// рамка скругления экрана iPhone для наглядности
const mask = `<div style="position:fixed;inset:0;pointer-events:none;z-index:9999;border-radius:55px;box-shadow:0 0 0 40px #000"></div><div style="position:fixed;bottom:8px;left:50%;transform:translateX(-50%);width:134px;height:5px;border-radius:3px;background:#000;z-index:9999"></div>`
await p.evaluate((m) => document.body.insertAdjacentHTML('beforeend', m), mask)
await p.screenshot({ path: `${out}/23-safe-chat.png` })
await p.locator('header button').first().click()
await p.waitForTimeout(500)
await p.screenshot({ path: `${out}/24-safe-sidebar.png` })
await b.close()
console.log('ok')
