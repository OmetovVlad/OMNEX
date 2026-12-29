// Тема v2: предпросмотр, установка с коммита, стиль, шрифты, раскладка, иконки и сброс.
// Запуск против собранного фронтенда: npx vite preview --port 5198 и TEST_ORIGIN=http://localhost:5198.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const browser = await chromium.launch({ channel: process.env.TEST_CHANNEL || 'msedge' })
const page = await browser.newPage({ viewport: { width: 1400, height: 900 }, colorScheme: 'dark' })
page.setDefaultTimeout(5000)
const errors = []
page.on('pageerror', (error) => errors.push(error.message))

const COMMIT = 'd'.repeat(40)
const PEN = 'M4 20h16M6 16l10-10 2 2-10 10H6z'
const pkg = {
  repo: 'sample/terminal', revision: 'e'.repeat(40), commit: COMMIT,
  manifest: {
    schema_version: 2, type: 'theme', base: 'dark', name: 'Терминал', description: 'Прямые углы', version: '1.0.0',
    style: { radius: 0, pills: false, shadows: 'flat', density: 'compact' },
    fonts: { sans: { file: 'fonts/sans.woff2', family: ['IBM Plex Sans'], weight: '100 900' }, mono: { file: '', family: ['Consolas'], weight: '400' } },
    layout: { areas: ['sidebar rail', 'sidebar panel', 'sidebar main'] },
    icons: 'icons.svg',
  },
  assets: {
    fonts: ['sans'],
    icons: {
      'square-pen': { width: 24, height: 24, node: [['path', { d: PEN, 'stroke-width': '1.5' }]] },
      'not-in-omnex': { width: 16, height: 16, node: [['circle', { cx: '8', cy: '8', r: '6' }]] },
    },
  },
}
const restores = []
const session = { id: 'sample', title: 'Проверка', engine: 'claude', cwd: null, folder: null, updated: Date.now() }

await page.route('https://telegram.org/**', (route) => route.abort())
await page.route('**/api/**', (route) => {
  const url = new URL(route.request().url())
  if (url.pathname === '/api/marketplace/catalog') return route.fulfill({ json: { items: [{ repo: pkg.repo, description: 'Тема' }], more: false } })
  if (url.pathname.startsWith('/api/marketplace/package/')) return route.fulfill({ json: pkg })
  // Кеш сервера пуст: шрифт не находится, Omnex один раз просит скачать файлы темы заново.
  if (url.pathname.startsWith('/api/theme-assets/')) return route.fulfill({ status: 404, json: { detail: 'Файл не найден' } })
  if (url.pathname.startsWith('/api/marketplace/theme-assets/')) {
    restores.push([url.pathname, route.request().postDataJSON()])
    return route.fulfill({ json: pkg.assets })
  }
  const data = {
    '/api/auth/me': { authenticated: true, totp: false },
    '/api/meta': { models: [], efforts: [], modes: [], roots: [], default_model: null, default_mode: 'default' },
    '/api/projects': [], '/api/projects/known-folders': [], '/api/projects/hidden': [], '/api/addons': [],
    '/api/accounts': { accounts: [], defaultAccount: { claude: null, codex: null } },
    '/api/sessions': [session], '/api/jobs': { tasks: [], status: { state: 'idle' }, found: true },
  }[url.pathname]
  return route.fulfill({ json: data ?? {} })
})
await page.routeWebSocket('**/api/ws', (socket) => {
  socket.onMessage((raw) => {
    const message = JSON.parse(String(raw))
    if (message.op !== 'subscribe') return
    socket.send(JSON.stringify({ type: 'snapshot', sid: message.sid, cwd: null, folder: null, engine: 'claude', seq: 0,
      items: [], prefs: { model: null, mode: 'default', effort: null }, state: { running: false, queued: 0, model: null, started: null } }))
  })
  socket.send(JSON.stringify({ type: 'hello', running: [] }))
})

const rootVar = (name) => page.locator('html').evaluate((root, name) => root.style.getPropertyValue(name), name)
const box = (selector) => page.locator(selector).first().boundingBox()
const penPath = () => page.getByRole('button', { name: 'Новая сессия', exact: true }).first().locator('svg path').first().getAttribute('d')

try {
  await page.goto(`${process.env.TEST_ORIGIN || 'http://localhost:5198'}/#/s/sample`)
  const marketplace = page.getByRole('dialog', { name: 'Маркетплейс' })
  const button = (name) => marketplace.getByRole('button', { name, exact: true })
  const defaultPen = await penPath()
  assert.notEqual(defaultPen, PEN)

  await page.getByRole('button', { name: 'Маркетплейс', exact: true }).click()
  await button('Подробнее: terminal').click()
  await marketplace.getByRole('img', { name: 'Схема раскладки' }).waitFor()
  await marketplace.getByText('Иконок в теме: 2, заменит в Omnex: 1.', { exact: false }).waitFor()
  await marketplace.getByText(/без скруглений, кнопки без «таблеток», без теней, компактно/).waitFor()
  await marketplace.getByText(`Коммит ${COMMIT.slice(0, 7)}`, { exact: false }).waitFor()
  if (process.env.PREVIEW_SHOT) await marketplace.screenshot({ path: process.env.PREVIEW_SHOT })
  await button('Установить').click()
  await button('Применить тему').click()
  await button('Закрыть').click()

  // Стиль и шрифты.
  assert.equal(await rootVar('--radius-md'), '0rem')
  assert.equal(await rootVar('--radius-pill'), '0rem')
  assert.equal(await rootVar('--spacing'), '0.22rem')
  assert.equal(await page.locator('html').getAttribute('data-shadows'), 'flat')
  assert.match(await rootVar('--font-sans'), /^'Omnex Theme sans', 'IBM Plex Sans', ui-sans-serif/)
  assert.match(await rootVar('--font-mono'), /^'Consolas', ui-monospace/)
  for (let i = 0; i < 50 && !restores.length; i++) await page.waitForTimeout(100)
  assert.deepEqual(restores, [[`/api/marketplace/theme-assets/sample/terminal`, { commit: COMMIT }]])

  // Иконки: своя у «Новой сессии», остальные стандартные.
  assert.equal(await penPath(), PEN)
  assert.equal(await page.getByRole('button', { name: 'Новая сессия', exact: true }).first().locator('svg').getAttribute('stroke-width'), '2')

  // Раскладка: кнопки инструментов и панель над чатом, меню слева во всю высоту.
  const shell = page.locator('.app-shell')
  assert.equal(await shell.getAttribute('data-layout'), '')
  assert.equal(await shell.evaluate((el) => getComputedStyle(el).display), 'grid')
  assert.equal(await page.locator('.app-tool-rail').getAttribute('data-place'), 'top')
  assert.equal(await page.locator('.app-sidebar').getAttribute('data-place'), 'left')
  const rail = await box('.app-tool-rail')
  const main = await box('.app-main')
  const sidebar = await box('.app-sidebar')
  assert.ok(rail.y < main.y && rail.height <= 52, `кнопки над чатом: ${JSON.stringify(rail)}`)
  assert.ok(Math.abs(rail.x - main.x) < 2 && Math.abs(rail.width - main.width) < 2, 'кнопки по ширине чата')
  assert.ok(sidebar.x < main.x && sidebar.height > 850, 'меню слева во всю высоту')
  await page.locator('.app-tool-rail .workspace-tool').first().click()
  const panel = await box('.app-tool-panel')
  assert.equal(await page.locator('.app-tool-panel').getAttribute('data-place'), 'top')
  assert.ok(panel.y >= rail.y + rail.height - 1 && panel.y + panel.height <= (await box('.app-main')).y + 1, 'панель между кнопками и чатом')
  assert.equal(Math.round(panel.height), 360)
  assert.equal(await page.locator('.app-tool-panel > .layout-resizer').getAttribute('aria-orientation'), 'horizontal')
  await page.screenshot({ path: process.env.SHOT || 'theme-v2.png' })

  // Ручка снизу панели меняет высоту.
  const handle = await box('.app-tool-panel > .layout-resizer')
  await page.mouse.move(handle.x + handle.width / 2, handle.y + handle.height / 2)
  await page.mouse.down()
  await page.mouse.move(handle.x + handle.width / 2, handle.y + handle.height / 2 + 80, { steps: 4 })
  await page.mouse.up()
  assert.equal(Math.round((await box('.app-tool-panel')).height), 440)

  // После перезагрузки тема на месте.
  await page.reload()
  await page.locator('.app-shell[data-layout]').waitFor()
  assert.equal(await penPath(), PEN)
  assert.equal(await rootVar('--radius-md'), '0rem')

  // Узкое окно: стандартная раскладка.
  await page.setViewportSize({ width: 900, height: 800 })
  await page.locator('.app-shell:not([data-layout])').waitFor()
  assert.equal(await shell.getAttribute('data-layout'), null)
  assert.equal(await page.locator('.app-tool-rail').getAttribute('data-place'), null)
  await page.setViewportSize({ width: 1400, height: 900 })
  await page.locator('.app-shell[data-layout]').waitFor()

  // Системная тема: всё сброшено.
  await page.getByRole('button', { name: 'Маркетплейс', exact: true }).click()
  await button('Установлено · 1').click()
  await button('Подробнее: Терминал').click()
  await button('Вернуть тему OMNEX').click()
  await button('Закрыть').click()
  assert.equal(await shell.getAttribute('data-layout'), null)
  assert.equal(await rootVar('--radius-md'), '')
  assert.equal(await rootVar('--font-sans'), '')
  assert.equal(await page.locator('html').getAttribute('data-shadows'), null)
  assert.equal(await penPath(), defaultPen)
  assert.deepEqual(errors, [])
  console.log('theme v2: preview, install, style, fonts with restore, icons, layout, resize, persistence, narrow fallback and reset passed')
} finally {
  await browser.close()
}
