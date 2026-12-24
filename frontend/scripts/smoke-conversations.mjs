// Run backend/scripts/conversation_smoke_server.py first.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const browser = await chromium.launch({ channel: process.env.TEST_CHANNEL || 'msedge', headless: true })
try {
  for (const viewport of [{ width: 1280, height: 900 }, { width: 390, height: 844 }]) {
    const context = await browser.newContext({ viewport })
    const page = await context.newPage()
    const errors = []
    page.on('pageerror', error => errors.push(error.message))
    await page.goto('http://127.0.0.1:8792/test-login')
    const picker = page.getByRole('button', { name: 'Агент для следующего сообщения' })
    await picker.waitFor()
    const text = page.locator('textarea').first()
    for (const [engine, message] of [['claude', 'Design'], ['codex', 'Implement'], ['claude', 'Review']]) {
      await picker.click()
      if (viewport.width < 768) await page.locator('.sheet-body').waitFor()
      else await page.getByRole('menu').waitFor()
      await page.getByRole('menuitem', { name: engine === 'codex' ? 'Codex' : 'Claude', exact: true }).click()
      await page.waitForFunction(e => document.querySelector('textarea')?.placeholder.includes(e), engine === 'codex' ? 'Codex' : 'Claude')
      await text.fill(`${message} ${viewport.width}`)
      await page.getByRole('button', { name: 'Отправить', exact: true }).click()
      await page.waitForFunction(() => !document.querySelector('textarea')?.placeholder.includes('работает'))
    }
    await page.reload()
    await picker.waitFor()
    assert.equal((await picker.textContent()).trim(), 'Claude')
    assert(await page.getByText(`Design ${viewport.width}`, { exact: true }).count())
    assert(await page.getByText(`Implement ${viewport.width}`, { exact: true }).count())
    assert(await page.getByText(`Review ${viewport.width}`, { exact: true }).count())
    assert.equal(await page.getByText('conversation_history', { exact: false }).count(), 0)
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false)
    assert.deepEqual(errors, [])
    console.log(`Conversation UI ${viewport.width}px: passed`)
    await context.close()
  }
} finally {
  await browser.close()
}
