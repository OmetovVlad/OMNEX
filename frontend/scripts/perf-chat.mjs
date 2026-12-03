// Замер длинной сессии: node scripts/perf-chat.mjs <token> <порт> <sid>
import { chromium } from 'playwright-core'
const [token, port, sid] = process.argv.slice(2)
const b = await chromium.launch({ channel: 'msedge' })
const c = await b.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 3, isMobile: true, hasTouch: true })
await c.addInitScript((t) => sessionStorage.setItem('token', t), token)
const p = await c.newPage()
const t0 = Date.now()
await p.goto(`http://127.0.0.1:${port}/#/s/${sid}`)
await p.waitForFunction(() => document.querySelectorAll('main .space-y-4 > div').length > 5, null, { timeout: 60000 })
console.log('открытие сессии:', Date.now() - t0, 'мс')
const stats = await p.evaluate(() => ({
  dom: document.querySelectorAll('*').length,
  items: document.querySelectorAll('main .space-y-4 > div').length,
  earlier: document.querySelector('main button')?.textContent,
}))
console.log('узлов DOM:', stats.dom, '| элементов чата:', stats.items, '|', stats.earlier)
// прокрутка вверх-вниз: считаем кадры дольше 50 мс
const jank = await p.evaluate(async () => {
  const el = document.querySelector('main .overflow-y-auto')
  let long = 0, frames = 0, last = performance.now()
  const step = (r) => new Promise((res) => requestAnimationFrame((t) => { if (t - last > 50) long++; frames++; last = t; res(r) }))
  for (let i = 0; i < 120; i++) { el.scrollTop -= 120; await step() }
  for (let i = 0; i < 120; i++) { el.scrollTop += 120; await step() }
  return { frames, long }
})
console.log('прокрутка: кадров', jank.frames, '| длинных (>50 мс):', jank.long)
await b.close()
