// Browser regression with mocked APIs: never modifies the real Codex configuration.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const browser = await chromium.launch({ channel: process.env.TEST_CHANNEL || 'msedge' })
try {
  for (const mobile of [false, true]) {
    const context = await browser.newContext({ viewport: mobile ? { width: 390, height: 844 } : { width: 1440, height: 1000 }, isMobile: mobile, hasTouch: mobile })
    const page = await context.newPage()
    page.setDefaultTimeout(7000)
    const errors = [], writes = [], queries = []
    let installed = [], fail = false
    page.on('pageerror', e => errors.push(e.message))
    const server = { name: 'io.test/docs', title: 'Test Docs', version: '1.2.3', description: 'Search documentation', packages: [{ registryType: 'npm', identifier: '@test/docs', version: '1.2.3', transport: { type: 'stdio' }, environmentVariables: [{ name: 'API_KEY', isRequired: true }] }] }
    await page.route('**/api/**', async route => {
      const req = route.request(), url = new URL(req.url())
      let data
      if (url.pathname === '/api/auth/me') data = { authenticated: false, totp: false }
      else if (url.pathname === '/api/limits/codex') data = { limits: null }
      else if (url.pathname === '/api/jobs') data = { tasks: [], status: { state: 'idle' }, found: true }
      else if (url.pathname === '/api/meta') data = { models: [], codex_models: [], roots: [] }
      else if ((url.pathname === '/api/projects' || url.pathname === '/api/projects/known-folders' || url.pathname === '/api/sessions')) data = []
      else if (url.pathname === '/api/accounts') data = { accounts: [{ id: 'c1', engine: 'claude', name: 'Аккаунт', email: null, kind: 'system', status: 'ok', isDefault: true }], defaultAccount: { claude: 'c1', codex: null } }
      else if (url.pathname === '/api/skills') data = []
      else if (url.pathname.endsWith('/caps')) data = { commands: [], agents: [], mcp: [], context: { categories: [] } }
      else if (url.pathname === '/api/codex/mcp/catalog') {
        queries.push(url.searchParams.get('q'))
        if (fail) return route.fulfill({ status: 502, json: { detail: 'Каталог временно недоступен' } })
        data = url.searchParams.get('cursor') ? { servers: [{ ...server, name: 'io.test/remote', title: 'Remote Docs', packages: [], remotes: [{ type: 'streamable-http', url: 'https://example.org/mcp' }] }], nextCursor: null } : { servers: [server], nextCursor: 'page2' }
      } else if (url.pathname === '/api/codex/mcp') {
        if (req.method() === 'POST') { const body = req.postDataJSON(); writes.push(body); installed.push({ name: body.name, transport: body.transport, enabled: true }); data = { ok: true } }
        else data = installed
      } else if (url.pathname.startsWith('/api/codex/mcp/') && req.method() === 'DELETE') { installed = []; data = { ok: true } }
      else throw new Error(`Unexpected API ${url.pathname}`)
      await route.fulfill({ json: data })
    })
    await page.goto('http://127.0.0.1:5173')
    await page.getByRole('button', { name: 'Войти', exact: true }).waitFor()
    await page.evaluate(async () => {
      const { useStore } = await import('/src/store.ts')
      const view = { sid: 'mcp-test', cwd: 'D:/Project', engine: 'codex', seq: 0, loaded: true, items: [], prefs: { model: null, mode: 'acceptEdits', effort: null }, state: { running: false, queued: 0 } }
      useStore.setState({ auth: 'in', conn: 'online', current: view.sid, views: { [view.sid]: view }, engine: 'codex', sessions: [], limits: null })
    })
    await page.getByTitle('Скиллы, агенты, MCP, контекст').click()
    await page.getByRole('button', { name: /^MCP/ }).click()
    await page.getByText('Test Docs', { exact: true }).waitFor()
    const search = page.getByRole('textbox', { name: 'Поиск MCP по имени' })
    await search.fill('do')
    await page.getByText('Введите минимум 3 символа.').waitFor()
    await search.fill('docs')
    await page.getByText('Test Docs', { exact: true }).waitFor()
    assert.equal(queries.at(-1), 'docs')
    await page.getByRole('button', { name: 'Загрузить ещё' }).click()
    await page.getByText('Remote Docs', { exact: true }).waitFor()
    await page.getByRole('button', { name: 'Настроить', exact: true }).first().click()
    await page.getByRole('button', { name: 'Подключить', exact: true }).click()
    await page.getByText('Заполните обязательные параметры', { exact: true }).waitFor()
    assert.equal(writes.length, 0)
    await page.getByLabel('Переменные окружения (JSON)').fill('{"API_KEY":"test-secret"}')
    await page.getByRole('button', { name: 'Подключить', exact: true }).click()
    await page.getByTitle('Удалить io-test-docs').waitFor()
    assert.deepEqual(writes[0].args, ['-y', '@test/docs@1.2.3'])
    assert.equal(writes[0].env.API_KEY, 'test-secret')
    page.once('dialog', dialog => dialog.accept())
    await page.getByTitle('Удалить io-test-docs').click()
    await page.getByText('Подключений пока нет.').waitFor()
    await page.getByRole('button', { name: 'Свой сервер', exact: true }).click()
    await page.getByLabel('Имя в Codex').fill('my-http')
    await page.getByLabel('URL', { exact: true }).fill('https://example.org/mcp')
    await page.getByRole('button', { name: 'Подключить', exact: true }).click()
    await page.getByTitle('Удалить my-http').waitFor()
    assert.equal(writes.at(-1).transport, 'http')
    fail = true
    await search.fill('failure')
    await page.getByText('Каталог временно недоступен', { exact: false }).waitFor()
    fail = false
    await page.getByRole('button', { name: 'Повторить', exact: true }).click()
    await page.getByText('Test Docs', { exact: true }).waitFor()
    assert.deepEqual(errors, [])
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false)
    await page.screenshot({ path: `../screenshots/mcp-${mobile ? 'mobile' : 'desktop'}.png` })
    console.log(`${mobile ? 'Mobile' : 'Desktop'}: catalog, search, pagination, installation, validation, deletion and retry passed`)
    await context.close()
  }
} finally { await browser.close() }
