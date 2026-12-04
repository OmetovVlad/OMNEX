// Smoke and screenshots for the Git client window against backend/scripts/git_smoke_server.py (port 8794).
//   node scripts/shot-git-client.mjs [outDir]
import { appendFileSync } from 'node:fs'
import { join } from 'node:path'
import { chromium } from 'playwright-core'

const out = process.argv[2] || '.'
const base = 'http://127.0.0.1:8794'
const browser = await chromium.launch({ channel: 'msedge' })
const page = await browser.newPage({ viewport: { width: 1500, height: 950 }, deviceScaleFactor: 1 })
const errors = []
page.on('pageerror', (e) => errors.push(String(e)))
page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()) })
const shot = (name) => page.screenshot({ path: `${out}/${name}.png` })
const win = page.locator('.app-window', { has: page.locator('.git-client') })

try {
  await page.goto(`${base}/test-login`)
  await page.waitForSelector('[data-tool="git"]')
  await page.click('[data-tool="git"]')
  await page.getByRole('button', { name: /Демо-проект/ }).first().click()
  await page.getByRole('button', { name: 'Открыть Git-клиент в окне' }).click()
  await win.waitFor()
  await page.waitForSelector('.git-row.is-selected')
  await page.waitForTimeout(400)
  await shot('git-1-commits')

  // Детали коммита и дифф файла
  await page.locator('.git-row', { hasText: 'Добавлен конфиг' }).click()
  await page.waitForSelector('.git-file-row.is-selected')
  await page.waitForSelector('.git-line')
  await shot('git-2-merge-commit')

  // Контекстное меню коммита
  await page.locator('.git-row', { hasText: 'Новое приветствие' }).click({ button: 'right' })
  await page.waitForSelector('[role="menu"]')
  await page.waitForTimeout(400)
  await shot('git-3-commit-menu')
  await page.keyboard.press('Escape')

  // Поиск по сообщению и история файла
  await page.getByLabel('Поиск коммитов').fill('приветствие')
  await page.waitForSelector('text=Найдено: 1')
  await page.waitForSelector('.git-row.is-selected')
  await shot('git-3b-search')
  await page.getByLabel('Поиск коммитов').fill('')
  await page.locator('.git-file-row', { hasText: 'app.ts' }).first().click({ button: 'right' })
  await page.getByRole('menuitem', { name: 'История файла' }).click()
  await page.waitForSelector('text=История файла')
  await page.waitForTimeout(500)
  if (await page.locator('.git-row').count() < 2) throw new Error('file history is empty')
  await page.getByRole('button', { name: 'Сбросить' }).click()

  // Ветка в сайдбаре: переход к её коммиту
  await page.locator('.git-side-row', { hasText: 'develop' }).first().click()
  await page.waitForTimeout(300)

  // Локальные изменения: построчная подготовка (свежая правка — чтобы прогон можно было повторять)
  const fixture = await (await page.request.get(`${base}/test-fixture`)).json()
  appendFileSync(join(fixture.repo, 'src', 'app.ts'), `export const build = ${Date.now()}
export const smoke = true
`)
  await page.locator('.git-side-row', { hasText: 'Локальные изменения' }).click()
  await page.locator('[aria-label="Неподготовленные файлы"] .git-file-row', { hasText: 'app.ts' }).click()
  await page.waitForSelector('.git-line.is-add, .git-line.is-del')
  await page.locator('.git-line.is-add .git-gutter, .git-line.is-del .git-gutter').first().click()
  await page.waitForSelector('text=Выбрано строк: 1')
  await shot('git-4-line-selection')
  await page.getByRole('button', { name: 'Подготовить строки' }).click()
  await page.locator('[aria-label="Подготовленные файлы"] .git-file-row', { hasText: 'app.ts' }).waitFor()
  await page.locator('[aria-label="Подготовленные файлы"] .git-file-row', { hasText: 'app.ts' }).click()
  await page.waitForSelector('.git-line')
  await page.getByRole('button', { name: /В две колонки/ }).click()
  await page.waitForSelector('.git-split-row')
  await page.waitForTimeout(300)
  await shot('git-5-staged-split')
  await page.getByRole('button', { name: /Подряд/ }).click()

  // Диалог слияния
  await page.getByRole('button', { name: 'Merge', exact: true }).click()
  await page.waitForSelector('form[role="dialog"]')
  await page.waitForTimeout(400)
  await shot('git-6-merge-dialog')
  await page.keyboard.press('Escape')

  // Blame файла из рабочей копии
  await page.locator('.git-side-row', { hasText: 'Локальные изменения' }).click()
  await page.locator('[aria-label="Неподготовленные файлы"] .git-file-row', { hasText: 'app.ts' }).click({ button: 'right' })
  await page.getByRole('menuitem', { name: /Blame/ }).click()
  await page.waitForSelector('.git-blame-line.is-start')
  await page.waitForTimeout(300)
  await shot('git-7-blame')
  await page.getByRole('button', { name: 'Закрыть blame' }).click()

  // Сравнение двух коммитов: щелчок и Ctrl+щелчок
  await page.locator('.git-side-row', { hasText: 'Все коммиты' }).click()
  await page.locator('.git-row', { hasText: 'Первый коммит' }).click()
  await page.locator('.git-row', { hasText: 'Новое приветствие' }).click({ modifiers: ['Control'] })
  await page.waitForSelector('text=Сравнение коммитов')
  await page.waitForSelector('.git-line')
  await shot('git-8-compare')
  await page.getByRole('button', { name: 'Закрыть сравнение' }).click()

  // Интерактивный rebase: переименовать последний коммит
  await page.locator('.git-row', { hasText: 'Новое приветствие' }).click({ button: 'right' })
  await page.getByRole('menuitem', { name: /Интерактивный rebase/ }).click()
  await page.waitForSelector('.git-rebase-row')
  const message = page.getByLabel('Сообщение коммита', { exact: true }).last()
  const renamed = `Новое приветствие (rebase ${Date.now().toString(36)})`
  await message.fill(renamed)
  await page.waitForTimeout(300)
  await shot('git-9-rebase')
  await page.getByRole('button', { name: 'Начать rebase' }).click()
  await page.locator('.git-row', { hasText: renamed }).waitFor()

  // Worktree: создать рядом и открыть
  await page.getByRole('button', { name: 'Новая рабочая копия', exact: true }).click()
  await page.getByLabel('Ветка', { exact: true }).fill('smoke/wt-' + Date.now().toString(36))
  await page.getByLabel('Имя папки').fill('wt-' + Date.now().toString(36))
  await page.getByLabel('Открыть её в клиенте').check()
  await page.getByRole('button', { name: 'Создать', exact: true }).click()
  await page.locator('.app-window h2', { hasText: 'Git · wt-' }).waitFor()
  await page.waitForTimeout(500)
  await shot('git-10-worktree')

  console.log(errors.length ? `Console errors:\n${errors.join('\n')}` : 'No console errors')
} catch (e) {
  await shot('git-error')
  console.error(e)
  console.log(errors.join('\n'))
  process.exitCode = 1
} finally {
  await browser.close()
}
