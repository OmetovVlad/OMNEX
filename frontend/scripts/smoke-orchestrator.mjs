// Режим оркестратора в окне выбора модели. Сначала npm run build и backend/scripts/conversation_smoke_server.py.
// Снимки: SHOTS=<папка> node scripts/smoke-orchestrator.mjs
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const origin = 'http://127.0.0.1:8792'
const browser = await chromium.launch({ channel: process.env.TEST_CHANNEL || 'msedge', headless: true })
try {
  for (const viewport of [{ width: 1280, height: 900 }, { width: 390, height: 844 }]) {
    const mobile = viewport.width < 768
    const context = await browser.newContext({ viewport, isMobile: mobile, hasTouch: mobile, locale: 'ru-RU' })
    const page = await context.newPage()
    const errors = []
    page.on('pageerror', (error) => errors.push(error.message))
    await page.goto(`${origin}/test-login`)
    const chip = page.locator('.composer button:has(> [title^="Размышление"])')
    const badge = chip.getByLabel('Режим оркестратора включён')
    const toggle = page.getByRole('switch', { name: 'Режим оркестратора' })
    const inProject = page.getByRole('switch', { name: 'Включать в новых чатах' })
    const workers = page.getByRole('radiogroup', { name: 'Модель исполнителей' })
    const performer = page.getByLabel('Кто исполняет')
    const effort = page.getByRole('radiogroup', { name: 'Размышление исполнителей' })
    const shot = (name) => process.env.SHOTS && page.screenshot({ path: `${process.env.SHOTS}/${name}-${viewport.width}.png` })
    const reopen = async () => {
      await page.reload()
      await chip.waitFor()
    }
    const project = async () => (await (await page.request.get(`${origin}/api/projects`)).json())[0]
    const create = async () => {
      const created = await page.request.post(`${origin}/api/sessions`, {
        headers: { origin }, data: { engine: 'claude', projectId: (await project()).id },
      })
      assert.ok(created.ok(), await created.text())
      return (await created.json()).id
    }
    const open = async (id) => {
      await page.goto(`${origin}/#/s/${id}`)
      await reopen()
    }

    const first = await create()
    await open(first)
    await chip.click()
    await toggle.waitFor()
    assert.equal(await toggle.getAttribute('aria-checked'), 'false')
    assert.equal(await workers.count(), 0)
    assert.equal(await inProject.count(), 0)
    await toggle.click()
    await badge.waitFor()
    assert.equal(await performer.inputValue(), 'claude|')
    assert.equal(await workers.getByRole('radio', { name: 'Sonnet' }).getAttribute('aria-checked'), 'true')
    assert.equal(await effort.getByRole('radio', { name: 'Средний' }).getAttribute('aria-checked'), 'true')
    assert.equal(await effort.getByRole('radio', { name: 'Авто' }).count(), 0)
    await effort.getByRole('radio', { name: 'Низкий' }).click()
    await effort.locator('[aria-checked=true][title="Низкий"]').waitFor()
    await inProject.scrollIntoViewIfNeeded()
    await shot('on')
    await inProject.click()
    await page.getByText(/Проект «Демо» · Sonnet.*низкий/).waitFor()
    assert.deepEqual((await project()).orchestrator, { on: true, engine: 'claude', account: null, model: 'sonnet', effort: 'low' })

    // настройки чата хранит сервер
    await reopen()
    await badge.waitFor()
    await shot('chip')
    // новый чат проекта начинает в режиме, старый его не теряет
    await open(await create())
    await badge.waitFor()

    // у Haiku из запасного списка нет уровней размышления
    await chip.click()
    await workers.getByRole('radio', { name: 'Haiku' }).click()
    await workers.locator('[aria-checked=true][title^="Haiku"]').waitFor()
    assert.equal(await effort.count(), 0)
    // выключаем в чате; строка проекта остаётся, чтобы его можно было выключить отсюда же
    await toggle.click()
    await badge.waitFor({ state: 'detached' })
    await inProject.click()
    await inProject.waitFor({ state: 'detached' })
    assert.equal((await project()).orchestrator, null)

    // первый чат всё ещё в режиме; режим, включённый в Claude, виден и после переключения на Codex
    await open(first)
    await badge.waitFor()
    await page.getByRole('button', { name: 'Агент для следующего сообщения' }).click()
    await page.getByRole('menuitem', { name: 'Codex', exact: true }).click()
    await page.waitForFunction(() => document.querySelector('textarea')?.placeholder.includes('Codex'))
    await badge.waitFor()
    await chip.click()
    await toggle.waitFor()
    assert.equal(await toggle.getAttribute('aria-checked'), 'true')
    assert.equal(await performer.inputValue(), 'claude|')
    await page.keyboard.press('Escape')
    await page.getByRole('button', { name: 'Агент для следующего сообщения' }).click()
    await page.getByRole('menuitem', { name: 'Claude', exact: true }).click()
    await badge.waitFor()
    assert.deepEqual(errors, [])
    console.log(`Orchestrator UI ${viewport.width}px: passed`)
    await context.close()
  }
} finally {
  await browser.close()
}
