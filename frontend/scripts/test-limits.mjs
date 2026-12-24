import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

// Run with the Vite dev server. All API requests stay inside the test.
const base = process.env.TEST_ORIGIN || 'http://127.0.0.1:5173'
const browser = await chromium.launch({ channel: process.env.TEST_CHANNEL || 'msedge' })
try {
  for (const mobile of [false, true]) {
    const context = await browser.newContext({ viewport: mobile ? { width: 390, height: 844 } : { width: 1440, height: 1000 }, isMobile: mobile, hasTouch: mobile })
    const page = await context.newPage()
    page.setDefaultTimeout(10_000)
    const errors = []
    page.on('pageerror', error => errors.push(error.message))
    const accounts = [
      { id: 'c1', engine: 'claude', name: 'First', email: 'first@example.com', kind: 'system', status: 'ok', isDefault: true },
      { id: 'c2', engine: 'claude', name: 'Second', email: 'second@example.com', kind: 'managed', status: 'ok', isDefault: false },
      { id: 'x1', engine: 'codex', name: 'Codex', email: 'codex@example.com', kind: 'system', status: 'ok', isDefault: true },
      { id: 'x2', engine: 'codex', name: 'Codex Flex', email: null, kind: 'managed', status: 'ok', isDefault: false },
    ]
    const defaultAccount = { claude: 'c1', codex: 'x1' }
    let codexLimits = { windows: { primary: { utilization: .14, resetsAt: null, name: '5 ч' }, secondary: { utilization: .02, resetsAt: null, name: 'Неделя' } }, updated: Date.now() / 1000, account: 'codex@example.com' }
    let release
    const claims = []
    let claimReply
    const resetsFor = { c1: { available: 1, cooldownUntil: null, updated: Date.now() / 1000, grants: [{
      id: 'full-reset', type: 'full', clears: ['five_hour', 'seven_day'], label: 'One full limit reset', left: 1, total: 1, startsAt: null,
      endsAt: Date.now() / 1000 + 3 * 86400, usableNow: true, requiresLimit: false, unavailable: null,
    }] } }
    await page.route('**/api/**', async route => {
      const url = new URL(route.request().url())
      if (url.pathname === '/api/limits/claude/resets') {
        if (route.request().method() === 'POST') {
          claims.push(route.request().postDataJSON())
          return route.fulfill(claimReply)
        }
        return route.fulfill({ json: { resets: resetsFor[url.searchParams.get('account')] ?? null } })
      }
      if (url.pathname === '/api/auth/me') return route.fulfill({ json: { authenticated: false, totp: false } })
      // Background widgets outside this test: no add-ons, Argus unavailable.
      if (url.pathname === '/api/addons') return route.fulfill({ json: [] })
      if (url.pathname === '/api/argus') return route.fulfill({ status: 404, json: { detail: 'Not found' } })
      if (url.pathname === '/api/accounts') return route.fulfill({ json: { accounts, defaultAccount } })
      if (url.pathname === '/api/limits/codex') {
        if (release) await new Promise(resolve => { release.resolve = resolve })
        if (url.searchParams.get('account') === 'x2') {
          return route.fulfill({ json: { limits: {
            windows: { primary: { utilization: .55, resetsAt: null, name: '1 ч' } }, updated: Date.now() / 1000,
          } } })
        }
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
    await update({ auth: 'in', conn: 'online', current: view.sid, views: { [view.sid]: view }, limits: { c1: claudeLimits }, defaultAccount, accounts })
    const badge = provider => page.locator(`button[title^="Лимиты подписки ${provider} —"]`)
    await badge('Claude').waitFor()
    assert.match(await badge('Claude').getAttribute('title'), /79%/)
    await page.waitForFunction(() => document.querySelector('button[title*="Доступно 1 сброс лимитов"]'))
    await badge('Claude').click()
    await page.getByTitle('first@example.com', { exact: true }).waitFor()
    // The reset cannot be undone: the first click (or a double click) only asks, and a refusal keeps the button.
    const useReset = page.getByRole('button', { name: 'Сбросить лимиты', exact: true })
    const confirmReset = page.getByRole('button', { name: 'Точно сбросить?', exact: true })
    await useReset.dblclick()
    await confirmReset.waitFor()
    assert.deepEqual(claims, [])
    claimReply = { status: 409, json: { detail: 'Этот не потрачен, повторите через минуту.' } }
    await page.waitForTimeout(600)
    await confirmReset.click()
    await page.getByRole('status').filter({ hasText: 'Этот не потрачен' }).waitFor()
    assert.deepEqual(claims, [{ account: 'c1', grant: 'full-reset' }])
    // After a successful reset the server broadcasts the new state to every open window.
    claimReply = { json: { message: 'Лимиты сброшены' } }
    await useReset.click()
    await page.waitForTimeout(600)
    await confirmReset.click()
    await page.getByRole('status').filter({ hasText: 'Лимиты сброшены' }).waitFor()
    assert.equal(claims.length, 2)
    // An unanswered question goes away by itself.
    await useReset.click()
    await confirmReset.waitFor()
    await useReset.waitFor()
    assert.equal(claims.length, 2)
    const saved = await page.evaluate(async () => {
      const { setLimitResets, useStore } = await import('/src/store.ts')
      const before = useStore.getState().limitResets.c1
      setLimitResets('c1', null)
      return before
    })
    await useReset.waitFor({ state: 'hidden' })
    await page.evaluate(async value => (await import('/src/store.ts')).setLimitResets('c1', value), saved)
    await page.keyboard.press('Escape')

    // An existing Codex chat must use Codex usage even if the global selection is Claude.
    await update({ views: { [view.sid]: { ...view, engine: 'codex' } } })
    await badge('Codex').waitFor()
    assert.match(await badge('Codex').getAttribute('title'), /14%/)
    assert.equal(await badge('Claude').count(), 0)
    await badge('Codex').click()
    await page.getByText('codex@example.com', { exact: true }).waitFor()
    assert.equal(await page.getByTitle('first@example.com', { exact: true }).count(), 0)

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
    release = null
    assert.match(await badge('Claude').getAttribute('title'), /43%/)
    assert.equal(await badge('Codex').count(), 0)

    // Both account views and the composer use the reset time from each window.
    await page.clock.install()
    const now = await page.evaluate(() => Date.now() / 1000)
    const first = { updated: now, windows: {
      five_hour: { utilization: .79, resetsAt: now + 35 },
      seven_day: { utilization: .34, resetsAt: null },
      seven_day_opus: { utilization: .25, resetsAt: null },
      extra: { utilization: .16, resetsAt: null, name: 'Дополнительное окно' },
    } }
    const second = { updated: now, windows: { five_hour: { utilization: .43, resetsAt: now + 10 } } }
    codexLimits = { updated: now, windows: {
      primary: { utilization: .02, resetsAt: null, name: 'Неделя' },
      secondary: { utilization: .14, resetsAt: now + 35, name: '5 ч' },
    } }
    await update({ engine: 'claude', limits: { c1: first, c2: second } })
    await badge('Claude').click()
    const countdown = page.getByText('сброс через 1 мин', { exact: true })
    await countdown.waitFor()
    await page.clock.fastForward(11_000)
    await page.getByText('0% · осталось 100%', { exact: true }).waitFor()
    assert.match(await badge('Claude').getAttribute('title'), /0%/)
    assert.equal(await countdown.count(), 0)
    await page.keyboard.press('Escape')

    if (mobile) await page.getByRole('button', { name: 'Меню', exact: true }).click()
    await page.getByTitle('Claude · first@example.com', { exact: true }).click()
    const choice = name => page.getByRole('menuitem', { name })
    await choice(/^first@example\.com/).getByText('5 ч · 79%', { exact: true }).waitFor()
    await choice(/^first@example\.com/).getByTitle(/Доступно 1 сброс лимитов/).waitFor()
    assert.equal(await choice(/^second@example\.com/).getByTitle(/сброс лимитов/).count(), 0)
    await choice(/^second@example\.com/).getByText('5 ч · 0%', { exact: true }).waitFor()
    await choice(/^codex@example\.com/).getByText('5 ч · 14%', { exact: true }).waitFor()
    await choice(/^Codex Flex/).getByText('5 ч · —', { exact: true }).waitFor()
    await page.clock.fastForward(25_000)
    await choice(/^first@example\.com/).getByText('5 ч · 0%', { exact: true }).waitFor()
    await choice(/^codex@example\.com/).getByText('5 ч · 0%', { exact: true }).waitFor()

    await choice(/^Аккаунты/).click()
    const modal = page.getByRole('dialog', { name: 'Аккаунты' })
    await modal.getByText('Неделя · Opus', { exact: true }).waitFor()
    await modal.getByText('Дополнительное окно', { exact: true }).waitFor()
    await modal.getByText('34% · осталось 66%', { exact: true }).waitFor()
    await modal.getByText('2% · осталось 98%', { exact: true }).waitFor()
    await modal.getByText('1 ч', { exact: true }).waitFor()
    assert.equal(await modal.getByRole('button', { name: 'Сбросить лимиты', exact: true }).count(), 1)
    const refreshedAt = await page.evaluate(() => Date.now() / 1000)
    await update({ limits: { c1: first, c2: { updated: refreshedAt, windows: { five_hour: { utilization: .12, resetsAt: refreshedAt + 10 } } } } })
    const refreshed = modal.getByText('12% · осталось 88%', { exact: true })
    await refreshed.waitFor()
    await page.clock.fastForward(11_000)
    await refreshed.waitFor({ state: 'hidden' })

    assert.deepEqual(errors, [])
    console.log(`${mobile ? 'Mobile' : 'Desktop'}: account windows, scheduled resets, limit resets, unavailable data, delayed response passed`)
    await context.close()
  }
} finally {
  await browser.close()
}
