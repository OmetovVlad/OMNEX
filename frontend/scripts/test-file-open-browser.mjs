// npm run dev; open it with Browser tool, then: node scripts/test-file-open-browser.mjs <CDP-port> [mobile]
// Attach to the owned shared browser. All API responses are fixtures; no agent or production data is used.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const [port, mode = 'desktop'] = process.argv.slice(2)
assert.match(port || '', /^\d+$/)
const base = 'http://127.0.0.1:5173'
const browser = await chromium.connectOverCDP(`http://127.0.0.1:${port}`)
const page = browser.contexts().flatMap(c => c.pages()).find(p => p.url().startsWith(base))
assert.ok(page, 'Open the dev site in the shared browser first')
page.setDefaultTimeout(5000)
await page.setViewportSize(mode === 'mobile' ? { width: 430, height: 844 } : { width: 1280, height: 800 })
const root = 'D:\\Проекты\\Тест файлов'
const other = `${root}\\Другая папка`
const file = (name, dir = root) => ({ name, path: `${dir}\\${name}`, dir: false, size: 32, mtime: 1, hidden: name.startsWith('.') })
const report = file('Отчёт.md'), source = file('example.ts'), binary = file('archive.zip', other), hidden = file('.hidden.txt')
const entries = [report, source, hidden, binary]
const missing = `${root}\\missing.txt`, slow = `${root}\\slow.txt`
const errors = [], unexpected = []
const onError = error => errors.push(error.message)
let downloadLinks = 0, downloads = 0
const onDownload = () => downloads++
page.on('pageerror', onError)
page.on('download', onDownload)
const routeApi = async route => {
  const url = new URL(route.request().url()), path = url.searchParams.get('path')?.replace(/\//g, '\\')
  const entry = entries.find(e => e.path === path)
  if (url.pathname === '/api/auth/me') return route.fulfill({ json: { authenticated: false, totp: false } })
  if (url.pathname === '/api/limits/codex') return route.fulfill({ json: { limits: null } })
  if (url.pathname === '/api/fs/roots') return route.fulfill({ json: { drives: [], places: [] } })
  if (url.pathname === '/api/fs/resolve') {
    if (path === slow) await new Promise(resolve => setTimeout(resolve, 150))
    if (path === missing) return route.fulfill({ status: 404, json: { detail: 'Файл или папка не найдены' } })
    const resolved = path === slow ? source.path : path
    return route.fulfill({ json: { path: resolved, dir: path === other, parent: resolved.slice(0, resolved.lastIndexOf('\\')) } })
  }
  if (url.pathname === '/api/fs/list') return route.fulfill({ json: {
    path, parent: root, entries: entries.filter(e => e.path.slice(0, e.path.lastIndexOf('\\')) === path && (!e.hidden || url.searchParams.get('hidden') === 'true')),
    truncated: false, hidden_count: 1,
  } })
  if (url.pathname === '/api/fs/preview') return route.fulfill({ json: entry === binary ? { kind: 'unsupported' } : {
    kind: 'text', content: entry === report ? '# Отчёт\n\n[Пример](example.ts)' : `Содержимое ${entry?.name}`, encoding: 'UTF-8',
  } })
  if (url.pathname === '/api/download/link') {
    downloadLinks++
    return route.fulfill({ json: { url: '/api/dl/test/archive.zip', name: 'archive.zip' } })
  }
  if (url.pathname === '/api/dl/test/archive.zip') return route.fulfill({ body: 'fixture', headers: { 'Content-Disposition': 'attachment; filename="archive.zip"' } })
  unexpected.push(url.pathname)
  return route.fulfill({ status: 500, json: { detail: `Unexpected API request: ${url.pathname}` } })
}
await page.route('**/api/**', routeApi)
try {
  await page.goto(base)
  await page.getByRole('button', { name: 'Войти', exact: true }).waitFor()
  await page.evaluate(async ({ root, report, source, binary, hidden, missing, slow }) => {
    const { useStore } = await import('/src/store.ts')
    const { ATTACH_MARK } = await import('/src/lib/files.ts')
    localStorage.setItem('fb:browse', root)
    localStorage.setItem('fb:hidden', 'false')
    const sid = 'file-open-test'
    const items = [
      { kind: 'user', id: 'attachment', images: 0, text: `${ATTACH_MARK}\n- Исходник — ${source.path} (32 Б)` },
      { kind: 'tool', id: 'write', name: 'Write', input: { file_path: source.path, content: 'example' }, result: { text: 'ok', is_error: false } },
      { kind: 'text', id: 'reply', text: [report, source, binary, hidden, { name: 'Нет файла', path: missing }, { name: 'Медленный', path: slow }, { name: 'Папка', path: binary.path.slice(0, binary.path.lastIndexOf('\\')) }].map(e => `[${e.name}](<${e.path.replace(/\\/g, '/')}>)`).join('\n\n') },
    ]
    const view = { sid, engine: 'codex', cwd: root, items, seq: 0, loaded: true,
      prefs: { model: null, mode: 'acceptEdits', effort: null }, state: { running: false, queued: 0, model: null, started: null } }
    history.replaceState(null, '', `#/s/${sid}`)
    useStore.setState({ auth: 'in', conn: 'online', engine: 'codex', current: sid, views: { [sid]: view }, sessions: [], activeTool: null, fileRequest: null, toast: null })
  }, { root, report, source, binary, hidden, missing, slow })
  const composer = page.getByRole('textbox', { name: 'Напишите задачу для Codex…' })
  await composer.fill('Несохранённый черновик')
  const chatUrl = page.url()
  const chip = entry => page.getByTitle(`Открыть в проводнике: ${entry.path.replace(/\\/g, '/')}`, { exact: true })
  const preview = page.getByRole('complementary', { name: 'Предпросмотр файла' })
  const open = async entry => {
    await chip(entry).click()
    await preview.getByText(entry.name, { exact: true }).waitFor()
    assert.equal(page.url(), chatUrl)
    assert.equal(await composer.inputValue(), 'Несохранённый черновик')
    assert.equal(downloadLinks, 0)
    assert.equal(downloads, 0)
    assert.equal(await page.getByRole('option', { name: entry.name, exact: true }).getAttribute('aria-selected'), 'true')
  }
  const close = () => page.getByRole('button', { name: 'Закрыть проводник', exact: true }).click()
  await open(report)
  await preview.getByRole('heading', { name: 'Отчёт', exact: true }).waitFor()
  if (mode === 'mobile') {
    assert.ok(Math.abs((await preview.boundingBox()).width - (await page.locator('.app-files-panel').boundingBox()).width) <= 1)
  } else {
    await page.getByRole('button', { name: 'Закрыть предпросмотр', exact: true }).click()
    await page.getByLabel('Фильтр в текущей папке', { exact: true }).fill('ничего не найдено')
    await open(source) // An already-open panel must clear its filter and select the new file.
    assert.equal(await page.getByLabel('Фильтр в текущей папке', { exact: true }).inputValue(), '')
    await open(report)
  }
  await close()
  await open(report) // Repeating the same request must reopen the preview.
  await preview.getByRole('button', { name: 'Пример', exact: true }).click()
  await preview.getByText(source.name, { exact: true }).waitFor()
  await close()
  await page.getByTitle(`Открыть в проводнике: ${source.path}`, { exact: true }).click()
  await preview.getByText(source.name, { exact: true }).waitFor()
  await close()
  await page.getByRole('button', { name: /^Действия/ }).click()
  await page.getByTitle('Открыть файл в проводнике', { exact: true }).click()
  await preview.getByText(source.name, { exact: true }).waitFor()
  await close()
  await open(hidden)
  await close()
  await chip({ path: missing }).click()
  await page.getByText('Файл или папка не найдены', { exact: true }).waitFor()
  await close()
  await open(binary)
  await preview.getByText('Предпросмотр этого формата недоступен', { exact: true }).waitFor()
  await close()
  await chip({ path: other }).click()
  await page.getByRole('option', { name: binary.name, exact: true }).waitFor()
  assert.equal(await preview.count(), 0)
  await close()
  if (mode !== 'mobile') {
    await chip({ path: slow }).click()
    await chip(report).click()
    await preview.getByText(report.name, { exact: true }).waitFor()
    await page.waitForTimeout(200)
    assert.equal(await preview.getByText(source.name, { exact: true }).count(), 0)
    await close()
  }
  await open(binary)
  await preview.getByRole('button', { name: 'Скачать', exact: true }).click()
  await page.waitForFunction(() => document.querySelector('a[download]') === null)
  assert.equal(downloadLinks, 1, 'Only the explicit Download button requests a download')
  assert.equal(page.url(), chatUrl)
  assert.deepEqual(errors, [])
  assert.deepEqual(unexpected, [])
  console.log(`${mode}: chat links, attachments, tool files, repeated opens, Markdown links, hidden/missing/binary files, folder navigation, draft preservation and explicit download passed`)
} finally {
  await page.unroute('**/api/**', routeApi)
  page.off('pageerror', onError)
  page.off('download', onDownload)
  await browser.close() // Disconnect the CDP client; the shared browser stays open.
}
