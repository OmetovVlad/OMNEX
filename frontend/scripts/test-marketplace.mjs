import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const browser = await chromium.launch({ channel: process.env.TEST_CHANNEL || 'msedge' })
const page = await browser.newPage({ viewport: { width: 1280, height: 900 }, colorScheme: 'dark' })
page.setDefaultTimeout(5000)
const errors = []
page.on('pageerror', (error) => errors.push(error.message))

const session = { id: 'sample', title: 'Проверка', engine: 'claude', cwd: null, folder: null, updated: Date.now() }
const packages = {
  theme: { repo: 'sample/twilight', revision: 'a'.repeat(40), manifest: {
    type: 'theme', base: 'dark', name: 'Сумерки', description: 'Холодная палитра', version: '1.0.0',
    colors: { bg: '#10121a', side: '#0c0e15', surface: '#181c28', surface2: '#23293a', line: '#3f475e', fg: '#f2f4ff',
      muted: '#a9b5d3', faint: '#8892b2', accent: '#cad4ff', 'accent-hi': '#e4e9ff', 'on-accent': '#161b2a' },
  } },
  addon: { repo: 'sample/review', revision: 'b'.repeat(40), manifest: {
    type: 'addon', name: 'Ревью', description: 'Шаблоны ревью', version: '1.0.0',
    actions: [{ label: 'План тестов', text: 'Предложи план проверок.' }],
  } },
}
const loadedPackages = []
const sends = []
let addonFailed = false
let catalogEmpty = false

await page.route('https://telegram.org/**', (route) => route.abort())
await page.route('**/api/**', (route) => {
  const url = new URL(route.request().url())
  const kind = url.searchParams.get('kind')
  if (url.pathname === '/api/marketplace/catalog') {
    if (kind === 'addon' && !addonFailed) {
      addonFailed = true
      return route.fulfill({ status: 503, json: { detail: 'GitHub временно недоступен' } })
    }
    return route.fulfill({ json: { items: catalogEmpty ? [] : [{ repo: packages[kind].repo, description: 'Публикация сообщества' }], more: false } })
  }
  if (url.pathname.startsWith('/api/marketplace/package/')) {
    loadedPackages.push(kind)
    return route.fulfill({ json: packages[kind] })
  }
  const data = {
    '/api/auth/me': { authenticated: true, totp: false },
    '/api/meta': { models: [], efforts: [], modes: [], roots: [], default_model: null, default_mode: 'default' },
    '/api/projects': [], '/api/projects/known-folders': [], '/api/projects/hidden': [],
    '/api/accounts': { accounts: [], defaultAccount: { claude: null, codex: null } },
    '/api/sessions': [session], '/api/jobs': { tasks: [], status: { state: 'idle' }, found: true }, '/api/addons': [],
  }[url.pathname]
  return route.fulfill({ json: data ?? {} })
})
await page.routeWebSocket('**/api/ws', (socket) => {
  socket.onMessage((raw) => {
    const message = JSON.parse(String(raw))
    if (message.op === 'send') sends.push(message)
    if (message.op !== 'subscribe') return
    socket.send(JSON.stringify({ type: 'snapshot', sid: message.sid, cwd: null, folder: null, engine: 'claude', seq: 0,
      items: [], prefs: { model: null, mode: 'default', effort: null }, state: { running: false, queued: 0, model: null, started: null } }))
  })
  socket.send(JSON.stringify({ type: 'hello', running: [] }))
})

try {
  await page.goto(`${process.env.TEST_ORIGIN || 'http://localhost:5173'}/#/s/sample`)
  const marketplace = page.getByRole('dialog', { name: 'Маркетплейс' })
  const open = () => page.getByRole('button', { name: 'Маркетплейс', exact: true }).click()
  const button = (name) => marketplace.getByRole('button', { name, exact: true })
  const addonDetails = () => marketplace.getByRole('article').filter({ hasText: packages.addon.repo })
    .getByRole('button', { name: 'Подробнее', exact: true })
  const palette = () => page.locator('html').evaluate((root) => root.style.getPropertyValue('--color-bg'))
  const draft = page.getByPlaceholder(/Напишите задачу/)

  await open()
  await button('Подробнее: twilight').waitFor()
  assert.deepEqual(loadedPackages, [])
  await button('Как опубликовать').click()
  await marketplace.getByText('omnex-theme', { exact: true }).waitFor()
  assert.equal(JSON.parse(await marketplace.locator('pre').textContent()).type, 'theme')
  await button('Плагин (аддон)').click()
  await marketplace.getByText('omnex-addon', { exact: true }).waitFor()
  const example = await marketplace.locator('pre').textContent()
  assert.equal(JSON.parse(example).type, 'addon')
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write'])
  await button('Копировать JSON').click()
  await page.getByText('Пример omnex.json скопирован', { exact: true }).waitFor()
  assert.deepEqual(JSON.parse(await page.evaluate(() => navigator.clipboard.readText())), JSON.parse(example))
  await button('Темы').click()
  await button('Подробнее: twilight').click()
  await marketplace.getByText('Предпросмотр', { exact: false }).waitFor()
  await button('Установить').click()
  assert.equal(await palette(), '')
  await button('Применить тему').click()
  assert.equal(await palette(), '#10121a')

  await button('Аддоны').click()
  await marketplace.getByRole('alert').getByText('GitHub временно недоступен').waitFor()
  await button('Повторить').click()
  await addonDetails().click()
  await marketplace.getByText('План тестов', { exact: true }).click()
  await marketplace.getByText('Предложи план проверок.', { exact: true }).waitFor()
  await button('Установить').click()
  await button('Закрыть').click()

  await draft.fill('Мой черновик')
  await page.getByRole('button', { name: 'Шаблоны аддонов' }).click()
  await page.getByRole('menuitem', { name: /План тестов/ }).click()
  assert.equal(await draft.inputValue(), 'Мой черновик\n\nПредложи план проверок.')
  assert.deepEqual(sends, [])

  packages.theme.revision = 'c'.repeat(40)
  packages.theme.manifest.version = '1.1.0'
  packages.theme.manifest.colors.bg = '#121423'
  await open()
  await button('Установлено · 2').click()
  await button('Подробнее: Сумерки').click()
  await button('Проверить обновления').click()
  assert.equal(await palette(), '#10121a')
  await button('Обновить').click()
  assert.equal(await palette(), '#121423')

  await page.reload()
  await draft.waitFor()
  assert.equal(await palette(), '#121423')
  await open()
  await button('Установлено · 2').click()
  await button('Подробнее: Сумерки').click()
  await button('Удалить').click()
  assert.equal(await palette(), '')
  await addonDetails().click()
  await button('Удалить').click()
  await button('Закрыть').click()
  await page.getByRole('button', { name: 'Шаблоны аддонов' }).waitFor({ state: 'detached' })

  catalogEmpty = true
  await page.setViewportSize({ width: 390, height: 844 })
  await page.locator('main header button').filter({ has: page.locator('.lucide-menu') }).click()
  await open()
  assert.equal(await marketplace.getAttribute('aria-modal'), 'true')
  await button('Аддоны').click()
  await button('Как добавить свой плагин').click()
  await marketplace.getByText('omnex-addon', { exact: true }).waitFor()
  assert.equal(JSON.parse(await marketplace.locator('pre').textContent()).type, 'addon')
  await button('Тема').click()
  await button('Копировать JSON').click()
  await page.waitForFunction(async () => JSON.parse(await navigator.clipboard.readText()).type === 'theme')
  await button('Закрыть').click()
  assert.deepEqual(loadedPackages, ['theme', 'addon', 'theme'])
  assert.deepEqual(errors, [])
  console.log('marketplace: publishing guide, clipboard, install/update, draft insertion, persistence and removal passed')
} finally {
  await browser.close()
}
