// Офлайн-тест в Edge. Из frontend запустить npm run dev и node scripts/test-scheduled-checks.mjs.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const base = process.env.TEST_ORIGIN || 'http://127.0.0.1:5173'
const prompt = 'Проверяй доступность сайта каждые десять минут.\nЕсли статус изменился, повтори запрос.\nУкажи время и код ответа.'
const xml = (decision, message) => `<heartbeat> <automation_id>site</automation_id>
  <decision>${decision}</decision> <message>${message}</message> </heartbeat>`
const items = [
  { id: 'question', kind: 'user', turnId: 'alert', text: prompt, images: 0 },
  { id: 'alert', kind: 'text', turnId: 'alert', text: xml('NOTIFY', '**Сайт снова доступен.**') },
  ...Array.from({ length: 11 }, (_, i) => [
    { kind: 'tool', name: 'Shell', id: 'tool' + i, turnId: String(i),
      input: { command: 'check site' }, result: { text: 'HTTP 200 OK', is_error: false } },
    { kind: 'text', id: 'answer' + i, turnId: String(i), timestamp: Date.UTC(2026, 11, 21, 10, 1 + i * 10),
      text: xml('DONT_NOTIFY', 'Открытых ошибок нет.') },
  ]).flat(),
]

const browser = await chromium.launch({ channel: process.env.TEST_CHANNEL || 'msedge' })
try {
  for (const mobile of [false, true]) {
    const viewport = mobile ? { width: 390, height: 844 } : { width: 1280, height: 900 }
    const context = await browser.newContext({ viewport, isMobile: mobile, hasTouch: mobile, timezoneId: 'Asia/Tomsk' })
    const page = await context.newPage()
    page.setDefaultTimeout(7500)
    const errors = []
    page.on('pageerror', e => errors.push(e.message))
    await page.addInitScript(() => {
      Object.defineProperty(navigator, 'clipboard', { value: { writeText: async text => { window.copiedText = text } } })
    })
    await page.route('https://telegram.org/**', route => route.abort())
    await page.route('**/api/**', route => {
      const path = new URL(route.request().url()).pathname
      if (path === '/api/auth/me') return route.fulfill({ json: { authenticated: false, totp: false } })
      if (path === '/api/limits/codex') return route.fulfill({ json: { limits: null } })
      if (path === '/api/jobs') return route.fulfill({ json: { tasks: [], status: { state: 'idle' }, found: true } })
      if (path === '/api/addons') return route.fulfill({ json: [] })
      if (path === '/api/argus') return route.fulfill({ json: { supported: false } })
      return route.abort()
    })
    await page.goto(base, { timeout: 25000 })
    await page.getByRole('button', { name: 'Войти', exact: true }).waitFor()
    await page.evaluate(async items => {
      const { useStore } = await import('/src/store.ts')
      const sid = 'schedule-test'
      const view = { sid, engine: 'codex', cwd: 'D:/Projects/site', seq: 0, loaded: true, items,
        prefs: { model: null, mode: 'acceptEdits', effort: null },
        state: { running: false, queued: 0, model: null, started: null } }
      useStore.setState({ auth: 'in', conn: 'online', current: sid, views: { [sid]: view }, engine: 'codex', sessions: [] })
    }, items)

    const chat = page.locator('.chat-scroll')
    const button = name => chat.getByRole('button', { name, exact: true })
    await chat.getByText('Отправлено запланированной задачей').waitFor()
    await chat.locator('strong').filter({ hasText: 'Сайт снова доступен.' }).waitFor()
    await button('Показать ещё').waitFor()
    await button('Скопировать').click()
    assert.equal(await page.evaluate(() => window.copiedText), prompt)
    await button('Показать ещё').click()
    await button('Свернуть').click()

    const group = button('11 запусков · Нет обновлений')
    assert.equal(await group.getAttribute('aria-expanded'), 'false')
    assert.doesNotMatch(await chat.innerText(), /NOTIFY|automation_id|heartbeat|Открытых ошибок|Действия/)
    if (mobile) await group.tap()
    else await group.press('Enter')
    const region = chat.getByRole('region', { name: 'Проверки по расписанию' })
    await region.waitFor()
    assert.equal(await region.getByRole('button').count(), 11)
    assert.equal(await region.locator('[data-tool-group]').count(), 0)
    await button('17:11').click()
    await region.getByText('Открытых ошибок нет.').waitFor()
    await region.getByRole('button', { name: /Действия · 1/ }).click()
    await region.getByText('HTTP 200 OK').waitFor()
    assert.doesNotMatch(await chat.innerText(), /heartbeat|NOTIFY|automation_id/)
    assert.ok(await region.evaluate(el => el.scrollWidth <= el.clientWidth + 1))
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth))
    await button('18:41').click()
    const answers = region.getByText('Открытых ошибок нет.')
    assert.equal(await answers.count(), 2)
    const inView = () => answers.last().evaluate(async el => {
      await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))
      const bounds = el.closest('[role="region"]').getBoundingClientRect()
      const answer = el.getBoundingClientRect()
      return answer.top >= bounds.top - 1 && answer.bottom <= bounds.bottom + 1
    })
    assert.ok(await inView(), 'Ответ последней проверки виден без дополнительной прокрутки')
    await region.getByRole('button', { name: /Действия · 1/ }).last().click()
    assert.ok(await inView(), 'Вложенные действия не выталкивают ответ из списка')
    await group.click()
    assert.equal(await group.getAttribute('aria-expanded'), 'false')
    assert.deepEqual(errors, [])
    console.log('OK', mobile ? 'mobile' : 'desktop')
    await context.close()
  }
} finally {
  await browser.close()
}
