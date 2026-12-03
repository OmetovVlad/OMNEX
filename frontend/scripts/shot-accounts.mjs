// Screenshots of the accounts UI against a running backend:
//   TEST_ORIGIN=http://127.0.0.1:8788 TEST_TOKEN=<token> node scripts/shot-accounts.mjs <out dir>
import { chromium } from 'playwright-core'

const base = process.env.TEST_ORIGIN || 'http://127.0.0.1:8788'
const out = process.argv[2] || '.'
const browser = await chromium.launch({ channel: 'msedge' })
try {
  for (const mobile of [false, true]) {
    const context = await browser.newContext({ viewport: mobile ? { width: 390, height: 844 } : { width: 1440, height: 900 }, isMobile: mobile, hasTouch: mobile })
    await context.addInitScript((token) => sessionStorage.setItem('token', token), process.env.TEST_TOKEN)
    const page = await context.newPage()
    const errors = []
    page.on('pageerror', (e) => errors.push(e.message))
    await page.goto(base)
    const prefix = mobile ? 'm' : 'd'
    if (mobile) await page.locator('header button').first().click()
    await page.getByRole('button', { name: 'Аккаунты', exact: true }).click()
    await page.waitForTimeout(1500)
    await page.screenshot({ path: `${out}/${prefix}-accounts.png` })
    await page.keyboard.press('Escape')
    await page.goto(`${base}/#/s/${process.env.TEST_CHAT}`)
    await page.waitForTimeout(1500)
    await page.screenshot({ path: `${out}/${prefix}-chat.png` })
    console.log(mobile ? 'mobile' : 'desktop', errors.length ? errors : 'ok')
    await context.close()
  }
} finally {
  await browser.close()
}
