import { chromium } from 'playwright-core'
import assert from 'node:assert/strict'
let token = ''
for await (const chunk of process.stdin) token += chunk
const config = JSON.parse(token)
token = config.token
const base = config.origin
const browser = await chromium.launch({ channel: process.env.TEST_CHANNEL || 'msedge' })
try {
  for (const mobile of [false, true]) {
    const context = await browser.newContext({ viewport: mobile ? { width: 390, height: 844 } : { width: 1440, height: 1000 }, isMobile: mobile, hasTouch: mobile })
    await context.addInitScript(t => { sessionStorage.setItem('token', t); localStorage.setItem('engine', 'claude') }, token)
    const page = await context.newPage()
    const errors = []
    page.on('pageerror', e => errors.push(e.message))
    let sid
    try {
      await page.goto(base)
      const sidebar = page.locator('aside')
      if (mobile) await page.locator('header button').first().click()
      await sidebar.getByRole('button', { name: /^Claude ·/ }).click()
      await page.getByRole('menuitem', { name: /^Codex(?: ·|$)/ }).click()
      assert.equal(await page.evaluate(() => localStorage.getItem('engine')), 'codex')
      if (mobile) await page.locator('header button').first().click()
      await sidebar.getByRole('button', { name: 'Новая сессия', exact: true }).click()
      assert.equal(await page.getByRole('button', { name: 'Codex', exact: true }).count(), 1)
      const created = page.waitForResponse(r => r.url().endsWith('/api/sessions') && r.request().method() === 'POST')
      await page.getByRole('button', { name: /claude-web/ }).first().click()
      const response = await created
      assert.equal(response.request().postDataJSON().engine, 'codex')
      assert.equal(response.status(), 200)
      sid = (await response.json()).id
      const picker = page.locator('button').filter({ has: page.locator('[title^="Размышление:"]') })
      await picker.click()
      await page.getByRole('button', { name: /^GPT-6-Astra/ }).click()
      await page.waitForFunction(() => document.querySelector('span[title^="Размышление:"]')?.parentElement?.textContent?.includes('GPT-6-Astra'))
      await page.getByRole('button', { name: 'Высокий', exact: true }).click()
      await page.waitForFunction(() => document.querySelector('[title="Размышление: Высокий"]'))
      await page.screenshot({ path: `../screenshots/accounts-${mobile ? 'mobile' : 'desktop'}.png` })
      await page.keyboard.press('Escape')
      await page.reload()
      await page.waitForFunction(() => document.querySelector('[title="Размышление: Высокий"]'))
      assert.match(await picker.textContent(), /GPT-6-Astra/)
      assert.deepEqual(errors, [])
      console.log(mobile ? 'Mobile: passed' : 'Desktop: passed')
    } catch (error) {
      await page.screenshot({ path: '../screenshots/accounts-failure.png' })
      throw error
    } finally {
      if (sid) await context.request.delete(`${base}/api/sessions/${sid}`, { headers: { Authorization: `Bearer ${token}` } })
      await context.close()
    }
  }
} finally { await browser.close() }
