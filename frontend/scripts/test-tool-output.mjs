// Offline browser regression: npm run dev, then node scripts/test-tool-output.mjs.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const base = process.env.TEST_ORIGIN || 'http://127.0.0.1:5173'
const snapshot = JSON.stringify({ title: 'Edit contest', elements: Array.from({ length: 500 }, (_, i) => ({ ref: `r${i}`, tag: 'button', text: 'Save', bounds: { x: 252.5, y: 580, width: 164, height: 48 } })) })
const log = Array.from({ length: 100 }, (_, i) => `Log line ${i}`).join('\n')
const failure = `Connection refused\n${log}`
const tool = (id, name, text, is_error = false) => ({ kind: 'tool', id, name, input: {}, result: { text, is_error } })
const fixtures = [
  tool('snapshot', 'mcp__webapp_browser__browserClick', snapshot),
  tool('mcp', 'mcp__webapp_browser__browserTabs', 'One tab open'),
  tool('log', 'Bash', log),
  tool('wrapped', 'PowerShell', 'x'.repeat(300)),
  tool('short', 'Shell', 'Build succeeded'),
  tool('empty', 'mcp__webapp_browser__browserScreenshot', ''),
  tool('error', 'mcp__webapp_browser__browserNavigate', failure, true),
  tool('short-error', 'WebFetch', 'Not found', true),
  tool('read', 'Read', log),
  tool('grep', 'Grep', 'src/main.ts:1:match'),
  tool('glob', 'Glob', 'src/main.ts'),
  tool('change', 'Изменение файлов', 'update D:/Projects/claude-web/frontend/scripts/test-tool-output.mjs'),
]

const browser = await chromium.launch({ channel: process.env.TEST_CHANNEL || 'msedge' })
try {
  for (const mobile of [false, true]) {
    const context = await browser.newContext({ viewport: mobile ? { width: 390, height: 844 } : { width: 1440, height: 1000 }, isMobile: mobile, hasTouch: mobile })
    await context.grantPermissions(['clipboard-read', 'clipboard-write'])
    const page = await context.newPage()
    page.setDefaultTimeout(5000)
    const errors = []
    page.on('pageerror', error => errors.push(error.message))
    await page.addInitScript(() => localStorage.setItem('theme', 'light'))
    await page.route('**/api/**', route => {
      const path = new URL(route.request().url()).pathname
      if (path === '/api/auth/me') return route.fulfill({ json: { authenticated: false, totp: false } })
      if (path === '/api/limits/codex') return route.fulfill({ json: { limits: null } })
      if (path === '/api/jobs') return route.fulfill({ json: { tasks: [], status: { state: 'idle' }, found: true } })
      return route.fulfill({ status: 404, json: { detail: 'Not found' } }) // аддоны и прочее тесту не нужны
    })
    await page.goto(base)
    await page.getByRole('button', { name: 'Войти', exact: true }).waitFor()
    const card = name => page.locator('main .group.space-y-1').filter({ has: page.getByText(name, { exact: true }) })
    for (const engine of ['claude', 'codex']) {
      const show = async (items, running = false) => page.evaluate(async ({ engine, items, running }) => {
        const { useStore } = await import('/src/store.ts')
        const sid = `${engine}-tool-test`
        const view = { sid, engine, cwd: null, seq: 0, loaded: true, items,
          prefs: { model: null, mode: 'acceptEdits', effort: null },
          state: { running, queued: 0, model: null, started: null } }
        useStore.setState({ auth: 'in', conn: 'online', current: sid, views: { [sid]: view }, engine, sessions: [], limits: {} })
      }, { engine, items, running })
      await show(fixtures)

      // Even short command logs and file changes stay out of the main conversation.
      const group = page.locator('[data-tool-group]')
      const actions = group.getByRole('button', { name: /^Действия/ })
      await actions.waitFor()
      assert.equal(await group.count(), 1)
      assert.equal(await actions.getAttribute('aria-expanded'), 'false')
      assert.match(await actions.innerText(), /Действия · 12 · 2 ошибки/)
      assert.equal(await page.locator('main .group.space-y-1').count(), 0)
      assert.equal(await page.locator('main pre').count(), 0)
      assert.ok((await group.boundingBox()).height < 80)
      await actions.focus()
      await page.keyboard.press('Enter')
      assert.equal(await card('Изменение файлов').locator('pre').innerText(), fixtures.at(-1).result.text)

      // The original bug: a huge, single-line browser JSON must not enter the DOM.
      const click = card('webapp_browser · browserClick')
      const toggle = click.getByRole('button', { name: /Показать результат/ })
      await toggle.waitFor()
      assert.equal(await toggle.getAttribute('aria-expanded'), 'false')
      assert.equal(await click.locator('pre').count(), 0)
      assert.ok((await click.boundingBox()).height < 100)
      for (const name of ['webapp_browser · browserTabs', 'Bash', 'PowerShell']) {
        assert.equal(await card(name).locator('pre').count(), 0)
        assert.equal(await card(name).getByRole('button').getAttribute('aria-expanded'), 'false')
      }
      assert.equal(await card('Shell').locator('pre').innerText(), 'Build succeeded')
      assert.match(await card('webapp_browser · browserScreenshot').innerText(), /пусто/)
      assert.equal(await card('WebFetch').locator('pre').innerText(), 'Not found')
      const error = card('webapp_browser · browserNavigate')
      assert.equal(await error.locator('pre').innerText(), 'Connection refused…')
      assert.equal(await error.getByRole('button').getAttribute('aria-expanded'), 'false')
      await error.getByRole('button').click()
      assert.equal(await error.getByRole('region').locator('pre').textContent(), failure)
      await error.getByRole('button', { name: /Свернуть результат/ }).click()

      for (const [name, label, text] of [['Read', /Прочитано 100 строк/, log], ['Grep', /Найдено: 1/, 'src/main.ts:1:match'], ['Glob', /Найдено: 1/, 'src/main.ts']]) {
        const c = card(name)
        await c.getByRole('button', { name: label }).click()
        assert.equal(await c.getByRole('region').locator('pre').textContent(), text)
        await c.getByRole('button', { name: label }).click()
        assert.equal(await c.locator('pre').count(), 0)
      }

      // Keyboard operation, complete output, bounded scrolling, and lossless copying.
      await toggle.focus()
      await page.keyboard.press('Enter')
      const panel = click.getByRole('region', { name: 'Полный результат инструмента' })
      await panel.waitFor()
      assert.equal(await panel.locator('pre').textContent(), snapshot)
      assert.equal(await click.getByRole('button', { name: /Свернуть результат/ }).getAttribute('aria-controls'), await panel.getAttribute('id'))
      const dimensions = await panel.evaluate(el => ({ height: el.clientHeight, content: el.scrollHeight, max: Math.min(384, window.innerHeight * 0.45) }))
      assert.ok(dimensions.height <= dimensions.max + 1)
      assert.ok(dimensions.content > dimensions.height)
      await click.getByRole('button', { name: 'Скопировать' }).click()
      assert.equal(await page.evaluate(() => navigator.clipboard.readText()), snapshot)
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth))
      if (engine === 'codex') {
        await click.scrollIntoViewIfNeeded()
        await page.screenshot({ path: `../screenshots/tool-output-expanded-${mobile ? 'mobile' : 'desktop'}.png` })
      }
      // The collapse control stays above the scroll area and works with Space too.
      const collapse = click.getByRole('button', { name: /Свернуть результат/ })
      await collapse.focus()
      await page.keyboard.press('Space')
      await toggle.waitFor()
      assert.equal(await click.locator('pre').count(), 0)
      assert.equal(await card('Bash').getByRole('button').getAttribute('aria-expanded'), 'false')
      if (engine === 'codex') {
        await click.scrollIntoViewIfNeeded()
        await page.screenshot({ path: `../screenshots/tool-output-${mobile ? 'mobile' : 'desktop'}.png` })
      }
      await actions.focus()
      await page.keyboard.press('Space')
      assert.equal(await page.locator('main .group.space-y-1').count(), 0)

      // New calls, completion, and errors never expand a collapsed group automatically.
      const pending = { ...tool('pending', 'Shell', ''), result: null }
      await show([...fixtures, pending], true)
      const executing = group.getByRole('button', { name: /^Выполняю действия/ })
      await executing.waitFor()
      assert.equal(await executing.getAttribute('aria-expanded'), 'false')
      assert.match(await executing.innerText(), /13/)
      await show([...fixtures, tool('pending', 'Shell', 'Done')])
      await actions.waitFor()
      assert.equal(await actions.getAttribute('aria-expanded'), 'false')
      assert.equal(await page.locator('main pre').count(), 0)
      if (engine === 'codex') await page.screenshot({ path: `../screenshots/tool-actions-${mobile ? 'mobile' : 'desktop'}.png` })

      // Messages and approval requests must stay visible and split action groups.
      const permission = { kind: 'permission', id: 'approval', token: 'test-token', tool: 'Shell', input: { command: 'deploy' }, tool_use_id: 'pending', title: null, reason: null, description: null, can_always: false, state: 'pending' }
      await show([fixtures[0], { kind: 'text', id: 'progress', text: 'Проверяю результат' }, pending, permission, fixtures[1]], true)
      await page.getByText('Проверяю результат', { exact: true }).waitFor()
      assert.equal(await group.count(), 3)
      assert.equal(await page.getByRole('button', { name: 'Разрешить', exact: true }).isVisible(), true)
      assert.match(await group.nth(1).innerText(), /требуется разрешение/)
      assert.equal(await page.locator('main pre').count(), 0)

      // Pagination counts groups, keeping a long batch complete across the page boundary.
      const batch = Array.from({ length: 80 }, (_, i) => tool(`batch-${i}`, 'Shell', `output ${i}`))
      const history = Array.from({ length: 65 }, (_, i) => ({ kind: 'user', id: `history-${i}`, text: `History ${i}`, images: 0 }))
      // Окно ленты считается при открытии чата, поэтому открываем его заново.
      await page.evaluate(async () => { const { useStore } = await import('/src/store.ts'); useStore.setState({ current: null }) })
      await show([...history, ...batch])
      await page.getByRole('button', { name: 'Показать ранние (6)', exact: true }).waitFor()
      assert.match(await group.innerText(), /Действия · 80/)
      await page.getByRole('button', { name: 'Показать ранние (6)', exact: true }).click()
      await page.getByText('History 0', { exact: true }).waitFor()
      assert.equal(await group.count(), 1)
      assert.equal(await group.getByRole('button').getAttribute('aria-expanded'), 'false')
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth))
      console.log(`${mobile ? 'Mobile' : 'Desktop'} / ${engine}: collapsed action groups, streaming, approvals, pagination, output details, keyboard and copy passed`)
    }
    assert.deepEqual(errors, [])
    await context.close()
  }
} finally {
  await browser.close()
}
