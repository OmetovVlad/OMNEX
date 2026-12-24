// Виджет Argus: карточка в маркетплейсе → подключение → установка → данные → состояния без данных.
// Запуск при открытом `npm run dev`: node scripts/test-argus.mjs (TEST_ORIGIN — другой адрес, SHOTS — папка для снимков).
import assert from 'node:assert/strict'
import { mkdirSync } from 'node:fs'
import { chromium } from 'playwright-core'

const shots = process.env.SHOTS
if (shots) mkdirSync(shots, { recursive: true })
const browser = await chromium.launch({ channel: process.env.TEST_CHANNEL || 'msedge' })
const page = await browser.newPage({ viewport: { width: 1280, height: 900 }, colorScheme: 'dark' })
page.setDefaultTimeout(6000)
const errors = []
page.on('pageerror', (error) => errors.push(error.message))

const session = { id: 'sample', title: 'Проверка', engine: 'claude', cwd: null, folder: null, updated: Date.now() }
let status = { supported: true, reason: null, homepage: 'https://github.com/Ray-lea/Argus', enabled: false, mcp: true, autostart: true,
  app: null, running: false, install: null }
let snapshotState = 'ok'
let tick = 0
const sorts = []
const puts = []
const installs = []
const stops = []
const processes = [
  { pid: 5216, started: '134423466081894538', name: 'Code.exe', memoryMiB: 680, blocked: null },
  { pid: 8124, started: '134423466081894539', name: 'Code.exe', memoryMiB: 320, blocked: null },
  { pid: 7352, started: '134423466081894540', name: 'explorer.exe', memoryMiB: 70, blocked: 'Компонент Windows' },
]

function overview() {
  tick += 1
  const wave = (base, amp, k = 1) => Math.max(0, Math.min(100, base + amp * Math.sin(tick / (2 * k))))
  return {
    cpu: { name: 'AMD Ryzen 7 7840HS', usagePercent: +wave(34, 22).toFixed(1), packageCelsius: 61, clockMHz: 4210, logicalProcessors: 16 },
    memory: { totalMiB: 32012, usedMiB: 25400, usedPercent: 79.3 },
    gpus: [{ name: 'NVIDIA GeForce RTX 4060', usagePercent: +wave(12, 10, 3).toFixed(1), dedicatedUsedMiB: 2100, dedicatedTotalMiB: 8188, celsius: 48 }],
    disks: [{ model: 'Samsung 990', volumes: ['C:'], activePercent: +wave(8, 7, 2).toFixed(1), readKiBps: 1830, writeKiBps: 420 },
      { model: 'WD SN770', volumes: ['D:'], activePercent: 2, readKiBps: 40, writeKiBps: 12 }],
    networkAdapters: [{ name: 'Wi-Fi', receiveKiBps: 2400 + 900 * Math.sin(tick), sendKiBps: 310 }],
    processes: { count: 312 },
    suspectedLeaks: tick > 2 ? [{ pid: 4242, name: 'LeakyHelper.exe', kind: 'handles' }] : [],
  }
}
const programs = [
  { name: 'chrome.exe', processes: 23, cpuPercent: 14.2, memoryMiB: 4210, gpuPercent: 3.1, diskReadKiBps: 120, diskWriteKiBps: 40, networkKiBps: null },
  { name: 'Code.exe', processes: 11, cpuPercent: 8.9, memoryMiB: 2380, gpuPercent: 0.4, diskReadKiBps: 30, diskWriteKiBps: 220, networkKiBps: null },
  { name: 'python.exe', processes: 4, cpuPercent: 6.1, memoryMiB: 940, gpuPercent: 0, diskReadKiBps: 900, diskWriteKiBps: 10, networkKiBps: null },
  { name: 'node.exe', processes: 6, cpuPercent: 3.3, memoryMiB: 1210, gpuPercent: 0, diskReadKiBps: 12, diskWriteKiBps: 8, networkKiBps: null },
  { name: 'argus.exe', processes: 1, cpuPercent: 0.6, memoryMiB: 180, gpuPercent: 0.2, diskReadKiBps: 0, diskWriteKiBps: 4, networkKiBps: null },
]

await page.route('https://telegram.org/**', (route) => route.abort())
await page.route('**/api/**', async (route) => {
  const request = route.request()
  const url = new URL(request.url())
  if (url.pathname === '/api/argus/processes') return route.fulfill({ json: processes })
  if (url.pathname === '/api/argus/processes/stop') {
    const body = request.postDataJSON()
    stops.push(body)
    if (body.pid !== 8124) return route.fulfill({ status: 409, json: { detail: 'Процесс сменился' } })
    processes.splice(1, 1)
    return route.fulfill({ json: { stopped: body.pid } })
  }
  if (url.pathname === '/api/argus') {
    if (request.method() === 'PUT') {
      const body = request.postDataJSON()
      puts.push(body)
      status = { ...status, ...body }
    }
    return route.fulfill({ json: status })
  }
  if (url.pathname === '/api/argus/install') {
    installs.push(request.postDataJSON().mode)
    status = { ...status, enabled: true, install: { mode: 'portable', stage: 'download', progress: 0.42, version: '0.9.1', error: null } }
    // Через секунду «скачалось»: появляется портативный Argus.
    setTimeout(() => {
      status = { ...status, app: { path: 'D:\\omnex\\data\\argus\\argus.exe', kind: 'portable', version: '0.9.0' }, running: true,
        install: { ...status.install, stage: 'done', progress: 1 } }
    }, 1200)
    return route.fulfill({ json: status })
  }
  if (url.pathname === '/api/argus/release') return route.fulfill({ json: { version: '0.9.1', url: 'https://github.com/Ray-lea/Argus/releases/tag/v0.9.1' } })
  if (url.pathname === '/api/argus/launch') return route.fulfill({ json: status })
  if (url.pathname === '/api/argus/snapshot') {
    sorts.push(url.searchParams.get('sort'))
    if (snapshotState !== 'ok') return route.fulfill({ json: { state: snapshotState, message: 'AI access is turned off in Argus.' } })
    return route.fulfill({ json: { state: 'ok', overview: overview(), top: { programs, note: 'Per-process network traffic is not measured.' } } })
  }
  if (url.pathname === '/api/marketplace/catalog') return route.fulfill({ json: { items: [], more: false } })
  const data = {
    '/api/auth/me': { authenticated: true, totp: false },
    '/api/meta': { models: [], efforts: [], modes: [], roots: [], default_model: null, default_mode: 'default', host: 'OMETOV-PC' },
    '/api/projects': [], '/api/projects/known-folders': [], '/api/projects/hidden': [],
    '/api/accounts': { accounts: [], defaultAccount: { claude: null, codex: null } },
    '/api/sessions': [session], '/api/jobs': { tasks: [], status: { state: 'idle' }, found: true }, '/api/addons': [],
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

try {
  await page.goto(`${process.env.TEST_ORIGIN || 'http://localhost:5173'}/#/s/sample`)
  // Пока виджет не подключён, кнопки в колонке инструментов нет.
  await page.getByRole('button', { name: 'Браузер', exact: true }).waitFor()
  assert.equal(await page.getByRole('button', { name: 'Argus', exact: true }).count(), 0)

  await page.getByRole('button', { name: 'Маркетплейс', exact: true }).click()
  await page.getByRole('button', { name: 'Аддоны', exact: true }).click()
  const card = page.getByRole('article').filter({ hasText: 'Argus — нагрузка ПК' })
  await card.waitFor()
  await page.getByRole('region', { name: 'Встроенные интеграции' }).waitFor()
  if (shots) await page.screenshot({ path: `${shots}/1-marketplace.png` })
  await card.getByRole('button', { name: 'Подключить' }).click()
  assert.deepEqual(puts.at(-1), { enabled: true })

  // Панель открылась на выборе способа установки.
  const panel = page.getByRole('region', { name: 'Argus' })
  await panel.getByText('Только виджет').waitFor()
  await page.getByRole('button', { name: 'Argus', exact: true }).waitFor()
  if (shots) await page.screenshot({ path: `${shots}/2-setup.png` })
  await panel.getByRole('button', { name: 'Скачать портативный' }).click()
  assert.deepEqual(installs, ['portable'])
  await panel.getByText(/Скачиваем Argus 0\.9\.1… 42%/).waitFor()

  // Скачалось → идут замеры.
  await panel.getByText('Процессор').waitFor({ timeout: 8000 })
  await panel.getByText('Code', { exact: true }).waitFor()
  await page.waitForTimeout(6500)
  await panel.getByText(/Похоже на утечку ресурсов: LeakyHelper/).waitFor()
  await panel.getByRole('button', { name: 'Обновить до 0.9.1' }).waitFor()
  if (shots) await page.screenshot({ path: `${shots}/3-widget.png` })
  await panel.getByRole('radio', { name: 'Память' }).click()
  await page.waitForTimeout(300)
  assert.equal(sorts.at(-1), 'memory')
  await panel.getByText('4,1 ГБ').waitFor()

  // Наведение на мини-график показывает точку истории.
  const spark = panel.getByRole('img', { name: /Загрузка процессора за/ })
  const box = await spark.boundingBox()
  await page.mouse.move(box.x + box.width * 0.7, box.y + box.height / 2)
  await panel.getByText(/с назад|сейчас/).first().waitFor()

  // MCP можно выключить из панели.
  await panel.getByRole('checkbox', { name: 'MCP Argus для Claude и Codex' }).uncheck()
  assert.deepEqual(puts.at(-1), { mcp: false })
  assert.equal(await panel.getByRole('button', { name: 'Спросить агента о нагрузке' }).count(), 0)

  // Доступ для ИИ выключен в Argus → инструкция и кнопка открыть окно.
  snapshotState = 'access_off'
  await panel.getByText('Включите доступ для ИИ в Argus').waitFor({ timeout: 5000 })
  await panel.getByText('Открыть окно Argus').waitFor()
  if (shots) await page.screenshot({ path: `${shots}/4-access-off.png` })

  // Светлая тема и узкое окно.
  snapshotState = 'ok'
  await page.emulateMedia({ colorScheme: 'light' })
  await page.setViewportSize({ width: 820, height: 900 })
  await panel.getByText('Процессор').waitFor({ timeout: 5000 })
  if (shots) await page.screenshot({ path: `${shots}/5-light.png` })

  // Два экземпляра одной программы. Отмена и завершение строго выбранного PID.
  await page.setViewportSize({ width: 390, height: 800 })
  await panel.getByRole('button', { name: 'Процессы Code.exe' }).click()
  const list = page.getByRole('region', { name: 'Процессы Argus' })
  const search = list.getByRole('textbox', { name: 'Имя или PID' })
  await list.getByText('PID 5216', { exact: false }).waitFor()
  assert.equal(await search.inputValue(), 'Code.exe')
  assert.equal(await list.getByRole('listitem').count(), 2)
  await list.getByRole('button', { name: /Завершить Code.exe, PID 5216/ }).click()
  await list.getByRole('button', { name: 'Отмена' }).click()
  assert.deepEqual(stops, [])
  await list.getByRole('button', { name: /Завершить Code.exe, PID 8124/ }).click()
  const dialog = list.getByRole('dialog', { name: /Code.exe .*8124/ })
  await dialog.getByText(/Несохранённые данные/).waitFor()
  if (shots) await page.screenshot({ path: `${shots}/6-confirm.png` })
  await dialog.getByRole('button', { name: 'Завершить процесс' }).click()
  await list.getByText(/PID 8124/).waitFor({ state: 'detached' })
  assert.deepEqual(stops, [{ pid: 8124, name: 'Code.exe', started: '134423466081894539', confirmed: true }])
  await list.getByRole('button', { name: 'Назад к нагрузке' }).click()
  await panel.getByRole('button', { name: 'Процессы', exact: true }).click()
  await list.getByText('Компонент Windows').waitFor()
  assert.equal(await list.getByRole('button', { name: /Завершить/ }).count(), 1)
  if (shots) await page.screenshot({ path: `${shots}/7-processes.png` })
  await search.fill('5216')
  assert.equal(await list.getByRole('listitem').count(), 1)
  await list.getByRole('button', { name: /Завершить Code.exe, PID 5216/ }).click()
  await list.getByRole('button', { name: 'Завершить процесс' }).click()
  await list.getByRole('alert').filter({ hasText: 'Процесс сменился' }).waitFor()

  assert.deepEqual(errors, [])
  console.log('test-argus: ok')
} finally {
  await browser.close()
}
