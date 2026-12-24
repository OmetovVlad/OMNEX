// Offline browser regression: run against a local Vite preview server.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const base = process.argv[2] || 'http://127.0.0.1:4173'
const browser = await chromium.launch({ channel: process.env.TEST_CHANNEL || 'msedge' })
try {
  for (const mobile of [false, true]) {
    const context = await browser.newContext({ viewport: mobile ? { width: 390, height: 844 } : { width: 1440, height: 1000 }, isMobile: mobile, hasTouch: mobile })
    const page = await context.newPage()
    const errors = []
    const writes = []
    const operations = []
    page.on('pageerror', e => errors.push(e.message))
    const sessions = ['claude', 'codex'].map(engine => ({ id: `${engine}-session`, title: `${engine} history`, cwd: 'D:\\Project', updated: 1, created: 1, running: false, accounts: { claude: 'c1', codex: 'x1' }, engine }))
    sessions.push({ ...sessions[0], id: 'claude-second', title: 'second account history', accounts: { claude: 'c2', codex: 'x1' } })
    const skill = engine => ({ name: `${engine}-skill`, description: `${engine} instructions`, scope: 'user', body: 'Instructions', path: `${engine}/SKILL.md`, extra: {}, files: [] })
    await page.route('**/api/**', async route => {
      const req = route.request()
      const url = new URL(req.url())
      const engine = url.searchParams.get('engine') || 'claude'
      let data
      switch (url.pathname) {
        case '/api/auth/me': data = { authenticated: true, totp: false }; break
        case '/api/meta': data = { models: [], codex_models: [], modes: ['default', 'acceptEdits', 'plan', 'bypassPermissions'], roots: [] }; break
        case '/api/projects':
        case '/api/projects/known-folders': data = []; break
        case '/api/accounts': data = { accounts: [{ id: 'c1', engine: 'claude', name: 'Test', email: null, kind: 'system', status: 'ok', isDefault: true }, { id: 'c2', engine: 'claude', name: 'Second', email: null, kind: 'managed', status: 'ok', isDefault: false }, { id: 'x1', engine: 'codex', name: 'Codex', email: 'codex@example.com', kind: 'system', status: 'ok', isDefault: true }], defaultAccount: { claude: 'c1', codex: 'x1' } }; break
        case '/api/jobs': data = { tasks: [], status: { state: 'idle' }, found: true }; break
        case '/api/limits/codex': data = { limits: null }; break
        case '/api/codex/mcp': data = [{ name: 'codex-docs', transport: 'http', enabled: true }]; break
        case '/api/codex/mcp/catalog': data = { servers: [], nextCursor: null }; break
        case '/api/sessions': data = sessions; break
        case '/api/skills/all': data = { user: [skill(engine)], projects: [], org: [] }; break
        case '/api/skills':
          if (req.method() === 'POST') { writes.push(req.postDataJSON()); data = { ok: true } }
          else data = [skill(engine)]
          break
        default:
          if (url.pathname.endsWith('/compact')) {
            assert.equal(req.method(), 'POST')
            writes.push({ compact: true })
            data = { ok: true }
          } else if (url.pathname.endsWith('/caps')) {
            const codex = url.pathname.includes('codex-session')
            data = { commands: [{ name: codex ? 'codex-skill' : 'claude-skill', description: 'Instructions', aliases: [], argumentHint: '', builtin: false }], agents: [], mcp: [{ name: codex ? 'codex-docs' : 'claude-docs', status: 'configured', tools: 0 }], context: { categories: [], total: 4200, max: null, percentage: null }, supports_compact: true }
          } else throw new Error(`Unhandled API ${url.pathname}`)
      }
      await route.fulfill({ json: data })
    })
    await page.routeWebSocket('**/api/ws', ws => {
      ws.onMessage(raw => {
        const msg = JSON.parse(raw)
        operations.push(msg)
        if (msg.op === 'subscribe') ws.send(JSON.stringify({ type: 'snapshot', sid: msg.sid, engine: msg.sid.startsWith('codex') ? 'codex' : 'claude', cwd: 'D:\\Project', items: [], seq: 0, state: { running: false, queued: 0, model: null, started: null }, prefs: { model: null, mode: msg.sid.startsWith('codex') ? 'acceptEdits' : 'default', effort: null } }))
      })
      ws.send(JSON.stringify({ type: 'hello', running: [], limits: null }))
    })
    await page.goto(base)
    const openSidebar = async () => { if (mobile) await page.locator('header button').first().click() }
    const sidebar = page.locator('aside')
    await openSidebar()
    // Unified history includes both assistants and every Claude account.
    await sidebar.getByRole('button', { name: /claude history/ }).waitFor()
    assert.equal(await sidebar.getByRole('button', { name: /codex history/ }).count(), 1)
    assert.equal(await sidebar.getByRole('button', { name: /second account history/ }).count(), 1)
    const toggleFilter = async account => {
      await sidebar.getByRole('button', { name: account }).click()
      await page.getByRole('menuitemcheckbox', { name: 'Только чаты выбранного аккаунта' }).click()
      await page.keyboard.press('Escape')
    }
    await toggleFilter(/^Claude ·/)
    assert.equal(await sidebar.getByRole('button', { name: /codex history/ }).count(), 0)
    assert.equal(await sidebar.getByRole('button', { name: /second account history/ }).count(), 0)
    await sidebar.getByRole('button', { name: 'показать все', exact: true }).click()
    await sidebar.getByRole('button', { name: 'Скиллы', exact: true }).click()
    await page.getByRole('button', { name: '/claude-skill' }).waitFor()
    await openSidebar()
    await sidebar.getByRole('button', { name: /^Claude ·/ }).click()
    await page.getByRole('menuitem', { name: 'Codex · codex@example.com', exact: true }).click()
    await page.getByRole('button', { name: '$codex-skill' }).waitFor()
    assert.equal(await page.getByRole('button', { name: '/claude-skill' }).count(), 0)
    assert.equal(await sidebar.getByRole('button', { name: 'Задания', exact: true }).count(), 0)
    await page.getByRole('button', { name: '$codex-skill' }).click()
    await page.getByText('Когда применять', { exact: true }).waitFor()
    await page.getByRole('button', { name: 'Сохранить', exact: true }).click()
    await page.getByRole('button', { name: '$codex-skill' }).waitFor()
    assert.equal(writes.at(-1).engine, 'codex')
    await openSidebar()
    assert.equal(await sidebar.getByRole('button', { name: /claude history/ }).count(), 1)
    await toggleFilter(/^Codex(?: ·|$)/)
    assert.equal(await sidebar.getByRole('button', { name: /claude history/ }).count(), 0)
    assert.equal(await sidebar.getByRole('button', { name: /second account history/ }).count(), 0)
    assert.equal(await sidebar.getByRole('button', { name: /codex history/ }).count(), 1)
    await page.reload()
    await page.getByRole('button', { name: '$codex-skill' }).waitFor()
    await openSidebar()
    assert.equal(await sidebar.getByRole('button', { name: /claude history/ }).count(), 0)
    await sidebar.getByRole('button', { name: 'показать все', exact: true }).click()
    await sidebar.getByRole('button', { name: /codex history/ }).click()
    const input = page.getByPlaceholder('Напишите задачу для Codex…')
    await input.waitFor()
    const chatList = mobile ? page.locator('main') : sidebar
    // Both the sidebar and mobile project tabs select the original assistant.
    await chatList.getByRole('button', { name: /claude history/ }).click()
    await page.getByPlaceholder('Напишите задачу для Claude…').waitFor()
    await chatList.getByRole('button', { name: /codex history/ }).click()
    await input.waitFor()
    await input.fill('$')
    await page.getByRole('button', { name: '$codex-skill Instructions' }).waitFor()
    await page.getByRole('button', { name: '$codex-skill Instructions' }).click()
    assert.equal(await input.inputValue(), '$codex-skill ')
    await page.getByTitle('Доступ к проекту: песочница workspace-write, без запросов разрешений').click()
    await page.getByRole('menuitem', { name: /Доступ к проекту/ }).waitFor()
    assert.equal(await page.getByRole('menuitem', { name: /Спрашивать разрешения/ }).count(), 0)
    await page.keyboard.press('Escape')
    await page.getByTitle('Скиллы, агенты, MCP, контекст').click()
    await page.getByRole('button', { name: /^MCP/ }).click()
    await page.getByTitle('Удалить codex-docs', { exact: true }).waitFor()
    await page.getByRole('button', { name: 'Контекст', exact: true }).click()
    await page.getByRole('button', { name: /Сжать контекст/ }).click()
    await page.getByText('Сжимаю контекст…', { exact: true }).waitFor()
    assert.equal(writes.at(-1).compact, true)
    const compactRequest = page.waitForResponse(r => r.url().endsWith('/compact') && r.request().method() === 'POST')
    await input.fill('/compact')
    await page.getByTitle('Отправить', { exact: true }).click()
    assert.equal((await compactRequest).status(), 200)
    assert.equal(operations.filter(op => op.op === 'send' && op.text === '/compact').length, 0)
    assert.deepEqual(errors, [])
    console.log(`${mobile ? 'Mobile' : 'Desktop'}: unified history, account filters, persistence, assistant selection, skills, modes, MCP and context passed`)
    await context.close()
  }
} finally { await browser.close() }
