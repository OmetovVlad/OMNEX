import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const browser = await chromium.launch({ channel: 'msedge' })
const origin = process.env.TEST_ORIGIN || 'http://localhost:5173'
const addon = { repo: 'sample/review', revision: 'a'.repeat(40), manifest: {
  type: 'addon', name: 'Ревью', description: 'Шаблоны ревью', version: '1.0.0',
  actions: [{ label: 'План тестов', text: 'Предложи план проверок.' }],
} }

async function run(width, height) {
  const page = await browser.newPage({ viewport: { width, height }, colorScheme: width > 600 ? 'dark' : 'light' })
  page.setDefaultTimeout(5000)
  const errors = []
  page.on('pageerror', (error) => errors.push(error.message))
  const installs = []
  const packages = []
  let metaRequests = 0
  let send
  const status = {
    type: 'update', state: 'idle', target: 'omnex', enabled: true, checked: Date.now() / 1000,
    current: { sha: 'a'.repeat(40), short: 'aaaaaaa', branch: 'main', date: '2026-10-25' },
    latest: null, repo: 'sample/omnex', available: false,
    cli: {
      claude: { current: '2.1.325', latest: '2.1.346', available: true },
      codex: { current: '0.176.1', latest: '0.177.4', available: true },
    },
  }
  await page.route('https://telegram.org/**', (route) => route.abort())
  await page.route('**/api/**', (route) => {
    const url = new URL(route.request().url())
    if (url.pathname === '/api/meta') metaRequests++
    if (url.pathname === '/api/update/apply') {
      assert.equal(route.request().method(), 'POST')
      const target = url.searchParams.get('target') || 'omnex'
      installs.push(target)
      return route.fulfill({ json: { ...status, target, state: 'updating' } })
    }
    if (url.pathname === '/api/marketplace/package/sample/review') {
      packages.push(url.searchParams.get('summary'))
      return route.fulfill({ json: { ...addon, revision: 'b'.repeat(40), manifest: { ...addon.manifest, version: '1.1.0' } } })
    }
    const data = {
      '/api/auth/me': { authenticated: true, totp: false },
      '/api/meta': { models: [], efforts: [], modes: [], roots: [], default_model: null, default_mode: 'default' },
      '/api/projects': [], '/api/projects/hidden': [], '/api/sessions': [], '/api/addons': [],
      '/api/accounts': { accounts: [], defaultAccount: { claude: null, codex: null } },
      '/api/jobs': { tasks: [], status: { state: 'idle' }, found: true },
      '/api/update/check': status,
    }[url.pathname]
    return route.fulfill({ json: data ?? {} })
  })
  await page.routeWebSocket('**/api/ws', (socket) => {
    send = (data) => socket.send(JSON.stringify(data))
    send({ type: 'hello', running: ['busy'], uiPrefs: { 'marketplace:v1': JSON.stringify([addon]) } })
    send(status)
  })
  try {
    await page.goto(origin)
    const toast = page.getByRole('status').filter({ hasText: 'Доступны обновления' })
    const dialog = page.getByRole('dialog', { name: 'Обновления' })
    const button = (name) => dialog.getByRole('button', { name, exact: true })
    await toast.waitFor()
    assert.match(await toast.textContent(), /Codex CLI 0\.177\.4/)
    assert.match(await toast.textContent(), /Claude Code 2\.1\.346/)
    const box = await toast.boundingBox()
    assert.ok(box.x >= 0 && width - box.x - box.width <= 24 && height - box.y - box.height <= 24)
    if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/toast-${width}.png` })
    await toast.getByText('Подробнее').click()
    await dialog.waitFor()
    assert.equal(await button('Обновить Codex CLI').isDisabled(), true)
    await dialog.getByText(/агенты закончат/).waitFor()
    send({ type: 'status', sid: 'busy', running: false })
    await dialog.getByText(/агенты закончат/).waitFor({ state: 'hidden' })
    assert.deepEqual(packages, [])
    await button('Проверить все').click()
    await button('Обновить…').waitFor()
    assert.deepEqual(packages, ['true'])
    assert.deepEqual(installs, [])
    assert.ok(await dialog.locator('.overflow-y-auto').first().evaluate(el => el.scrollWidth <= el.clientWidth))
    if (process.env.SHOTS) await dialog.screenshot({ path: `${process.env.SHOTS}/updates-${width}.png` })
    await button('Обновить…').click()
    await dialog.getByText('План тестов').waitFor()
    assert.deepEqual(packages, ['true', null])
    await button('Обновить').click()
    await button('Назад').click()
    await dialog.locator('section').getByText('Актуально').waitFor()
    await button('Обновить Codex CLI').click()
    await dialog.getByText('Установка…').waitFor()
    assert.equal(await button('Обновить Claude Code').isDisabled(), true)
    assert.deepEqual(installs, ['codex'])
    const before = metaRequests
    const refresh = page.waitForResponse('**/api/meta')
    status.cli.codex = { current: '0.177.4', latest: '0.177.4', available: false }
    send({ type: 'models_changed' })
    send(status)
    await refresh
    assert.ok(metaRequests > before)
    await page.getByText('Codex CLI обновлён до 0.177.4').waitFor()
    await button('Закрыть').click()
    await page.reload()
    await page.getByRole('button', { name: 'Доступны обновления', exact: true }).waitFor({ state: 'attached' })
    assert.equal(await page.getByText('Доступно обновление', { exact: true }).count(), 0)
    status.cli.claude.latest = '2.1.347'
    send(status)
    await page.getByText('Claude Code 2.1.347', { exact: true }).waitFor()
    await page.getByRole('button', { name: 'Скрыть уведомление об обновлении' }).click()
    if (width > 600) {
      await page.locator('button[title="Claude · Claude"]').click()
      await page.getByText('Обновления', { exact: true }).click()
      send({ type: 'status', sid: 'busy', running: false })
      await button('Обновить Claude Code').click()
      await dialog.getByText('Установка…').waitFor()
      assert.deepEqual(installs, ['codex', 'claude'])
      status.cli.claude = { current: '2.1.347', latest: '2.1.347', available: false }
      send({ ...status, available: true, latest: { sha: 'b'.repeat(40), short: 'bbbbbbb', behind: 1,
        commits: [{ sha: 'bbbbbbb', title: 'Добавлена функция', author: 'User', date: new Date().toISOString() }] } })
      await dialog.getByText(/Что нового/).click()
      await dialog.getByText('Добавлена функция').waitFor()
      await button('Обновить OMNEX').click()
      await dialog.getByText(/Страница перезагрузится/).waitFor()
      assert.deepEqual(installs, ['codex', 'claude', 'omnex'])
    }
    assert.deepEqual(errors, [])
    console.log(`Update UI OK ${width}×${height}`)
  } finally {
    await page.close()
  }
}

try {
  await run(1280, 900)
  await run(360, 740)
} finally {
  await browser.close()
}
