// Шапка и поле ввода на телефоне: node scripts/shot-composer.mjs <token> <порт> <папка> <sid>
import { chromium } from 'playwright-core'
const [token, port, out, sid] = process.argv.slice(2)
const b = await chromium.launch({ channel: 'msedge' })
const c = await b.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true })
await c.addInitScript((t) => { sessionStorage.setItem('token', t); localStorage.setItem('theme', 'light') }, token)
const p = await c.newPage()
await p.goto(`http://127.0.0.1:${port}/#/s/${sid}`)
await p.waitForTimeout(4000)
await p.locator('button[title^="Лимиты подписки"]').click()
await p.waitForTimeout(400)
await p.screenshot({ path: `${out}/22-limits-composer.png` })
await b.close()
console.log('ok')
