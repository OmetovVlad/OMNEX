// Offline browser regression: Vite dev server, no live Codex or subscription use.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const base = process.env.TEST_ORIGIN || 'http://127.0.0.1:5173'
const browser = await chromium.launch({ channel: process.env.TEST_CHANNEL || 'msedge' })
try {
  for (const mobile of [false, true]) {
    const context = await browser.newContext({ viewport: mobile ? { width: 390, height: 844 } : { width: 1440, height: 1000 }, isMobile: mobile, hasTouch: mobile })
    const page = await context.newPage()
    page.setDefaultTimeout(5000)
    const errors = []
    const writes = []
    page.on('pageerror', error => errors.push(error.message))
    await page.addInitScript(() => {
      localStorage.setItem('theme', 'light')
      // Previously configured Claude thresholds must not affect Codex.
      localStorage.setItem('ctxWarn', '300000')
      localStorage.setItem('ctxAlert', '500000')
    })
    await page.route('**/api/**', async route => {
      const url = new URL(route.request().url())
      if (url.pathname === '/api/auth/me') return route.fulfill({ json: { authenticated: false, totp: false } })
      if (url.pathname === '/api/limits/codex') return route.fulfill({ json: { limits: null } })
      if (url.pathname.endsWith('/compact')) {
        writes.push(url.pathname)
        return route.fulfill({ json: { ok: true } })
      }
      // Other parts of the page may read their own data; unexpected writes are errors.
      if (route.request().method() === 'GET') return route.fulfill({ status: 404, json: { detail: 'Not found' } })
      throw new Error(`Unexpected API request: ${url.pathname}`)
    })
    await page.goto(base)
    await page.getByRole('button', { name: 'Войти', exact: true }).waitFor()
    const view = {
      sid: 'context-test', cwd: 'D:/Projects/claude-web', engine: 'codex', seq: 0, loaded: true,
      items: [{ id: 'u', kind: 'user', text: 'Как расходуется лимит в длинной сессии?', images: 0 },
              { id: 'a', kind: 'text', text: 'Размер контекста показывает объём текущей истории. Расход зависит от запросов к модели, кэша и длины ответа.' }],
      prefs: { model: 'gpt-6.1-sol', mode: 'acceptEdits', effort: 'medium' },
      state: { running: false, queued: 0, model: null, started: null, context: 119262, context_window: 475000,
               context_model: 'gpt-6.1-sol', context_usage: { input_tokens: 119228, cached_input_tokens: 117888, output_tokens: 34, total_tokens: 119262 } },
    }
    const show = async (change = {}) => {
      const next = { ...view, ...change, state: { ...view.state, ...change.state } }
      await page.evaluate(async view => {
        const { useStore } = await import('/src/store.ts')
        useStore.setState({ auth: 'in', conn: 'online', current: view.sid, views: { [view.sid]: view },
          engine: 'claude', sessions: [], limits: {} })
      }, next)
    }
    const warning = page.locator('[data-context-warning]')
    const alert = page.locator('[data-context-warning][data-level="alert"]')
    const details = page.locator('[data-context-details]')
    const more = warning.getByRole('button', { name: 'Подробнее о контексте' })
    const costs = details.getByRole('button', { name: 'Как считается расход' })
    const closeDetails = async () => {
      await page.keyboard.press('Escape')
      await details.waitFor({ state: 'detached' })
    }
    await show({ state: { context: 99999 } })
    assert.equal(await warning.count(), 0)
    await show({ state: { context: 3717378, context_usage: undefined, context_window: undefined } })
    assert.equal(await warning.count(), 0)
    await show()
    await warning.waitFor()
    // On narrow screens the window size gives way to the percentage.
    assert.match(await warning.innerText(), mobile ? /119k\s*· 25%/ : /119k из 475k · 25%/)
    assert.equal(await alert.count(), 0)
    // One line: it must not push the conversation away.
    assert.ok((await warning.boundingBox()).height < 50)
    await more.click()
    assert.match(await details.innerText(), /кэш 98.9%/)
    await costs.click()
    assert.match(await details.innerText(), /7\.2k/)
    assert.match(await details.innerText(), /кэш стоит 5%/)
    assert.match(await details.innerText(), /По контексту нельзя точно рассчитать процент подписки/)

    // A missing model gets the observed cache stats, without guessed prices.
    await show({ state: { context_model: 'custom-model' } })
    assert.equal(await details.getByText('Эквивалент обычного входа ≈').count(), 0)
    assert.match(await details.innerText(), /Вход из кэша/)
    await show({ state: { context_model: 'gpt-6-sol' } })
    assert.match(await details.innerText(), /13k/)
    if (mobile) await page.screenshot({ path: '../screenshots/codex-context-details-mobile.png' })
    await closeDetails()

    await show({ state: { context: 220000 } })
    await alert.waitFor()
    // Layout remains within the phone width, with a usable composer below.
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth))
    const box = await warning.boundingBox()
    assert.ok(box.height < 50)
    if (mobile) await page.screenshot({ path: '../screenshots/codex-context-mobile.png' })

    // Busy, queued, and compacting sessions must not send duplicate compactions.
    for (const state of [{ running: true }, { queued: 1 }, { compacting: true }]) {
      await show({ state: { context: 220000, ...state } })
      assert.equal(await warning.getByRole('button', { name: /Сжать|Сжимаю/ }).isDisabled(), true)
    }
    await show({ state: { context: 220000 } })
    const compactResponse = page.waitForResponse(response => response.url().endsWith('/compact'))
    await warning.getByRole('button', { name: 'Сжать' }).click()
    await compactResponse
    assert.deepEqual(writes, ['/api/sessions/context-test/compact'])
    await show({ state: { context: null, context_usage: null } })
    await warning.waitFor({ state: 'detached' })

    // A small model still warns near capacity, even below the absolute threshold.
    await show({ state: { context: 85000, context_window: 100000 } })
    await alert.waitFor()
    assert.match(await warning.innerText(), /85%/)
    if (!mobile) assert.match(await warning.innerText(), /окно почти заполнено/)
    await show({ engine: 'claude', state: { context: 220000 } })
    await warning.waitFor({ state: 'detached' })
    await show({ engine: 'claude', state: { context: 350000 } })
    await warning.waitFor()
    assert.match(await warning.innerText(), /Контекст 350k/)
    await more.click()
    assert.match(await details.innerText(), /Настройки только для Claude/)
    assert.equal(await costs.count(), 0)
    await closeDetails()
    await show()
    await more.click()
    assert.match(await details.innerText(), /Настройки только для Codex/)
    // Raising the soft threshold also raises the hard threshold if necessary.
    await details.getByRole('button', { name: '100k', exact: true }).click()
    await page.getByRole('menuitem', { name: '300k', exact: true }).click()
    await warning.waitFor({ state: 'detached' })
    assert.deepEqual(await page.evaluate(() => [localStorage.getItem('ctxWarn:codex'), localStorage.getItem('ctxAlert:codex'), localStorage.getItem('ctxWarn'), localStorage.getItem('ctxAlert')]), ['300000', '300000', '300000', '500000'])
    // Switching chats restores the saved Codex thresholds.
    await show({ sid: 'another-chat', state: { context: 220000 } })
    assert.equal(await warning.count(), 0)
    await show({ sid: 'another-chat', state: { context: 350000 } })
    await alert.waitFor()

    const estimateChecks = await page.evaluate(async () => {
      const { codexInputEstimate } = await import('/src/lib/context-cost.ts')
      const usage = { input_tokens: 200000, cached_input_tokens: 190000, output_tokens: 100, total_tokens: 200100 }
      return {
        sol: codexInputEstimate(usage, 'gpt-6.1-sol').equivalent,
        luna: codexInputEstimate(usage, 'gpt-6-luna').equivalent,
        unknown: codexInputEstimate(usage, 'unknown').equivalent,
        reserved: codexInputEstimate(usage, 'constructor').equivalent,
        empty: codexInputEstimate({ ...usage, input_tokens: 0 }, 'gpt-6.1-sol'),
        clamped: codexInputEstimate({ ...usage, cached_input_tokens: 300000 }, 'gpt-6.1-sol').equivalent,
      }
    })
    assert.deepEqual(estimateChecks, { sol: 19500, luna: 29000, unknown: null, reserved: null, empty: null, clamped: 10000 })
    assert.deepEqual(errors, [])
    console.log(`${mobile ? 'Mobile' : 'Desktop'}: context thresholds, cache pricing, busy compaction, assistant isolation, layout passed`)
    await context.close()
  }
} finally {
  await browser.close()
}
