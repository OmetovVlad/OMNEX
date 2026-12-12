// Screenshots of the scenarios section against a live smoke server (backend/scripts/scenarios_smoke_server.py).
//   SMOKE=http://127.0.0.1:8796 OUT=D:/Projects/tmp/shots node scripts/shot-scenarios-live.mjs [runId]
import { mkdirSync } from 'node:fs'
import { chromium } from 'playwright-core'

const base = process.env.SMOKE || 'http://127.0.0.1:8796'
const out = process.env.OUT || 'shots'
const runId = process.argv[2]
mkdirSync(out, { recursive: true })
const browser = await chromium.launch({ channel: 'msedge' })
const errors = []
for (const [name, viewport] of [['desktop', { width: 1440, height: 900 }], ['mobile', { width: 390, height: 844 }]]) {
  const page = await browser.newPage({ viewport })
  page.on('pageerror', (e) => errors.push(`${name}: ${e.message}`))
  page.on('console', (m) => { if (m.type() === 'error') errors.push(`${name} console: ${m.text()}`) })
  await page.goto(`${base}/test-login`)
  await page.waitForTimeout(1500)
  await page.screenshot({ path: `${out}/${name}-list.png`, fullPage: false })
  if (runId) {
    await page.goto(`${base}/#/scenarios/run/${runId}`)
    await page.waitForTimeout(1500)
    await page.screenshot({ path: `${out}/${name}-run.png`, fullPage: true })
  }
  const scenarios = await (await page.request.get(`${base}/api/scenarios`)).json()
  const soundlink = scenarios.scenarios.find((s) => s.template === 'soundlink-linear')
  if (soundlink) {
    await page.goto(`${base}/#/scenarios/edit/${soundlink.id}`)
    await page.waitForTimeout(1500)
    await page.screenshot({ path: `${out}/${name}-editor.png`, fullPage: false })
  }
  await page.close()
}
await browser.close()
console.log(errors.length ? errors.join('\n') : 'no page errors')
