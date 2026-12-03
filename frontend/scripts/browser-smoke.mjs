// Run backend/scripts/browser_smoke_server.py first; this uses only its isolated fixture.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const base = 'http://127.0.0.1:8791'
const shotPrefix = process.env.BROWSER_SMOKE_SHOT_PREFIX || 'browser-live'
const browser = await chromium.launch({ executablePath: 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe', headless: true })
const errors = []
async function open(context, mobile = false) {
  const page = await context.newPage()
  page.on('pageerror', e => errors.push(e.message))
  await page.route('**/api/limits/codex', route => route.fulfill({ json: { limits: null } }))
  await page.goto(base + '/test-login')
  if (mobile) await page.locator('header button').first().click()
  await page.getByRole('button', { name: 'Браузер', exact: true }).click()
  await page.getByText('В эфире', { exact: true }).waitFor()
  return page
}
async function mcp(context, command, sid) {
  // sid = агент другого чата: у каждого чата своё окно браузера
  const response = await context.request.post(base + '/test-mcp' + (sid ? `?sid=${sid}` : ''), { data: command, timeout: 65000 })
  const body = await response.json()
  assert.equal(body.result?.isError, false, JSON.stringify(body))
  return body.result
}
async function snapshot(context) {
  return JSON.parse((await mcp(context, { action: 'snapshot' })).content[0].text)
}
async function tap(page, bounds) {
  const canvas = await page.locator('canvas').boundingBox()
  const logicalWidth = await page.locator('canvas').getAttribute('width')
  await page.touchscreen.tap(canvas.x + (bounds.x + bounds.width / 2) * canvas.width / Number(logicalWidth),
    canvas.y + (bounds.y + bounds.height / 2) * canvas.width / Number(logicalWidth))
}

try {
  const desktop = await browser.newContext({ viewport: { width: 1440, height: 1000 } })
  assert.equal((await desktop.request.get(base + '/api/browser')).status(), 401)
  await snapshot(desktop) // the agent's chat window opens; a panel without an open chat shows the latest window
  const page = await open(desktop)
  const windowSelect = page.getByRole('combobox', { name: 'Окно браузера', exact: true })
  assert.equal(await windowSelect.inputValue(), 'browser-smoke')
  assert.equal((await desktop.request.post(base + '/api/browser/agent', { data: {} })).status(), 401)
  assert.equal((await desktop.request.post(base + '/api/browser/stop', { headers: { Origin: 'https://evil.example' } })).status(), 403)
  await page.getByRole('button', { name: 'Взять управление', exact: true }).click()
  await page.getByRole('textbox', { name: 'Адрес сайта', exact: true }).fill(base + '/fixture')
  await page.getByRole('textbox', { name: 'Адрес сайта', exact: true }).press('Enter')
  // While the user controls this chat's window, another chat's agent works without waiting.
  const other = JSON.parse((await mcp(desktop, { action: 'navigate', url: base + '/fixture?other', wait_seconds: 0 }, 'browser-smoke-2')).content[0].text)
  assert.equal(other.url, base + '/fixture?other')
  await page.waitForFunction(() => document.querySelectorAll('select[aria-label="Окно браузера"] option').length === 2)
  await page.getByRole('button', { name: 'Вернуть агенту', exact: true }).click()
  await windowSelect.selectOption('browser-smoke-2')
  await page.waitForFunction(url => document.querySelector('input[aria-label="Адрес сайта"]')?.value === url, base + '/fixture?other')
  await page.screenshot({ path: `../screenshots/${shotPrefix}-windows.png` })
  await windowSelect.selectOption('browser-smoke')
  await page.waitForFunction(url => document.querySelector('input[aria-label="Адрес сайта"]')?.value === url, base + '/fixture')
  const initial = await snapshot(desktop)
  assert(initial.text.includes('Live browser test'))
  await mcp(desktop, { action: 'fill', ref: initial.elements.find(e => e.text === 'Name').ref, text: 'Agent live test' })
  await mcp(desktop, { action: 'click', ref: (await snapshot(desktop)).elements.find(e => e.text === 'Submit').ref })
  assert((await snapshot(desktop)).text.includes('Agent live test'))
  await page.screenshot({ path: `../screenshots/${shotPrefix}-desktop.png` })
  await desktop.close()

  const mobile = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true })
  const phone = await open(mobile, true)
  await phone.getByRole('button', { name: 'Взять управление', exact: true }).click()
  await phone.getByRole('button', { name: 'Мобильный вид', exact: true }).click()
  await phone.waitForFunction(() => document.querySelector('canvas')?.width === 430)
  await phone.getByRole('button', { name: 'Вернуть агенту', exact: true }).click()
  const mobileSnapshot = await snapshot(mobile)
  const name = mobileSnapshot.elements.find(e => e.text === 'Name')
  const submit = mobileSnapshot.elements.find(e => e.text === 'Submit')
  await phone.getByRole('button', { name: 'Взять управление', exact: true }).click()
  await phone.getByRole('button', { name: 'Вернуть агенту', exact: true }).waitFor()
  await tap(phone, name.bounds)
  await phone.getByRole('button', { name: 'Выделить всё', exact: true }).click()
  await phone.getByRole('textbox', { name: 'Текст для ввода на странице', exact: true }).fill('Phone manual test')
  await phone.getByRole('button', { name: 'Ввести текст', exact: true }).click()
  await tap(phone, submit.bounds)
  let finished = false
  const paused = snapshot(mobile).then(value => { finished = true; return value })
  await new Promise(resolve => setTimeout(resolve, 400))
  assert.equal(finished, false, 'MCP must wait for manual control to be released')
  await phone.screenshot({ path: `../screenshots/${shotPrefix}-mobile.png` })
  await phone.getByRole('button', { name: 'Вернуть агенту', exact: true }).click()
  assert((await paused).text.includes('Phone manual test'))
  assert.equal(await phone.evaluate(() => document.documentElement.scrollWidth > innerWidth), false)
  await phone.getByRole('button', { name: 'Взять управление', exact: true }).click()
  await phone.getByRole('button', { name: 'Вернуть агенту', exact: true }).waitFor()
  await phone.getByRole('button', { name: 'Закрыть панель', exact: true }).click()
  await snapshot(mobile) // A closed/disconnected panel must release the agent.
  await mobile.close()

  const anonymous = await browser.newContext()
  const outsider = await anonymous.newPage()
  await outsider.goto(base + '/fixture')
  const code = await outsider.evaluate(() => new Promise(resolve => {
    const ws = new WebSocket(`ws://${location.host}/api/browser/ws`)
    ws.onopen = () => ws.send(JSON.stringify({ op: 'auth', token: null }))
    ws.onclose = event => resolve(event.code)
  }))
  assert.equal(code, 4401)
  await anonymous.close()
  assert.deepEqual(errors, [])
  console.log('Live browser smoke passed: auth/CSRF, stream, per-chat windows in parallel and window switching, actual MCP fill/click, phone tap/text, mobile viewport, manual pause and disconnect recovery, desktop/mobile layouts.')
} finally {
  await browser.close()
}
