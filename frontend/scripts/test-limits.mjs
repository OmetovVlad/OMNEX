import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

// Run with the Vite dev server. All API requests stay inside the test.
const base = process.env.TEST_ORIGIN || 'http://127.0.0.1:5173'
const browser = await chromium.launch({ channel: 'msedge' })
try {
  for (const mobile of [false, true]) {
    const context = await browser.newContext({ viewport: mobile ? { width: 390, height: 844 } : { width: 1440, height: 1000 }, isMobile: mobile, hasTouch: mobile })
    const page = await context.newPage()
    page.setDefaultTimeout(10_000)
    const errors = []
    page.on('pageerror', error => errors.push(error.message))
    let codexLimits = { windows: { primary: { utilization: .14, resetsAt: null, name: '5 ч' }, secondary: { utilization: .02, resetsAt: null, name: 'Неделя' } }, updated: Date.now() / 1000, account: 'codex@example.com' }
    let release
    await page.route('**/api/**', async route => {
      if (route.request().url().endsWith('/api/auth/me')) return route.fulfill({ json: { authenticated: false, totp: false } })
      if (route.request().url().includes('/api/limits/codex')) {
        if (release) await new Promise(resolve => { release.resolve = resolve })
        return route.fulfill({ json: { limits: codexLimits } })
      }
      throw new Error(`Unexpected API request: ${route.request().url()}`)
    })
    await page.goto(base)
    await page.getByRole('button', { name: 'Войти', exact: true }).waitFor()
    const update = patch => page.evaluate(async patch => {
      const { useStore } = await import('/src/store.ts')
      useStore.setState(patch)
    }, patch)
    const claudeLimits = { windows: { five_hour: { utilization: .79, resetsAt: null }, seven_day: { utilization: .34, resetsAt: null } }, updated: Date.now() / 1000 }
    const view = { sid: 'usage-test', cwd: 'D:/Projects/claude-web', items: [], seq: 0, state: { running: false, queued: 0, model: null, started: null }, prefs: { model: null, mode: 'default', effort: null }, loaded: true, engine: 'claude', accounts: { claude: 'c1', codex: 'x1' } }
    await update({ auth: 'in', conn: 'online', current: view.sid, views: { [view.sid]: view }, limits: { c1: claudeLimits }, defaultAccount: { claude: 'c1', codex: 'x1' }, accounts: [{ id: 'c1', engine: 'claude', name: 'First', email: 'first@example.com', kind: 'system', status: 'ok', isDefault: true }, { id: 'c2', engine: 'claude', name: 'Second', email: 'second@example.com', kind: 'managed', status: 'ok', isDefault: false }, { id: 'x1', engine: 'codex', name: 'Codex', email: null, kind: 'system', status: 'ok', isDefault: true }] })
    const badge = provider => page.locator(`button[title^="Лимиты подписки ${provider} —"]`)
    await badge('Claude').waitFor()
    assert.match(await badge('Claude').getAttribute('title'), /79%/)
    await badge('Claude').click()
    await page.getByText('first@example.com', { exact: true }).waitFor()

    // An existing Codex chat must use Codex usage even if the global selection is Claude.
    await update({ views: { [view.sid]: { ...view, engine: 'codex' } } })
    await badge('Codex').waitFor()
    assert.match(await badge('Codex').getAttribute('title'), /14%/)
    assert.equal(await badge('Claude').count(), 0)
    await badge('Codex').click()
    await page.getByText('codex@example.com', { exact: true }).waitFor()
    assert.equal(await page.getByText('first@example.com', { exact: true }).count(), 0)

    // The chat's own Claude account decides which limits are shown.
    Object.assign(view, { accounts: { claude: 'c2', codex: 'x1' } })
    await update({ engine: 'codex', views: { [view.sid]: view }, limits: { c1: claudeLimits, c2: { ...claudeLimits, windows: { five_hour: { utilization: .43, resetsAt: null } } } } })
    await badge('Claude').waitFor()
    assert.match(await badge('Claude').getAttribute('title'), /43%/)
    await badge('Claude').click()
    await page.getByText('second@example.com', { exact: true }).waitFor()

    codexLimits = null
    const unavailable = page.waitForResponse(response => response.url().includes('/api/limits/codex'))
    await update({ views: { [view.sid]: { ...view, engine: 'codex' } } })
    await unavailable
    assert.equal(await badge('Claude').count(), 0)
    assert.equal(await badge('Codex').count(), 0)

    // A delayed response from the previous assistant must not replace Claude's limits.
    await update({ views: { [view.sid]: view } })
    release = {}
    const requested = page.waitForRequest(request => request.url().includes('/api/limits/codex'))
    await update({ views: { [view.sid]: { ...view, engine: 'codex' } } })
    await requested
    await update({ views: { [view.sid]: view } })
    codexLimits = { windows: { primary: { utilization: .99, resetsAt: null, name: '5 ч' } }, updated: Date.now() / 1000 }
    const response = page.waitForResponse(response => response.url().includes('/api/limits/codex'))
    release.resolve()
    await response
    assert.match(await badge('Claude').getAttribute('title'), /43%/)
    assert.equal(await badge('Codex').count(), 0)
    assert.deepEqual(errors, [])
    console.log(`${mobile ? 'Mobile' : 'Desktop'}: account/provider usage, unavailable data, delayed response passed`)
    await context.close()
  }
} finally {
  await browser.close()
}
