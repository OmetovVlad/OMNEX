// Run backend/scripts/jobs_smoke_server.py first.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const shots = process.env.SHOTS_DIR
const browser = await chromium.launch({ channel: process.env.TEST_CHANNEL || 'msedge', headless: true })
try {
  for (const viewport of [{ width: 1280, height: 900 }, { width: 390, height: 844 }]) {
    const mobile = viewport.width < 768
    const context = await browser.newContext({ viewport })
    const page = await context.newPage()
    const errors = []
    page.on('pageerror', (error) => errors.push(error.message))
    await page.goto('http://127.0.0.1:8793/test-login')
    await page.getByText('Ответ в обычном чате').waitFor()

    // чаты запусков не попадают в общий список
    if (mobile) await page.locator('header button').first().click()
    const nav = page.locator('aside nav')
    await nav.getByText('Новый чат').waitFor()
    assert.equal(await nav.getByText(/Запуск задания/).count(), 0)

    // на странице заданий — Claude, Codex и API-провайдеры
    await page.locator('aside').getByRole('button', { name: /Задания/ }).click()
    await page.getByText('Codex контент').waitFor()
    await page.getByText('Claude сводка').waitFor()
    await page.getByText('OpenRouter сводка').waitFor()
    await page.getByRole('tab', { name: /Codex/ }).click()
    assert.equal(await page.getByText('Claude сводка').count(), 0)
    // один подключённый API-провайдер — вкладка называется его именем
    await page.getByRole('tab', { name: /OpenRouter/ }).click()
    assert.equal(await page.getByText('Claude сводка').count(), 0)
    await page.getByText('OpenRouter сводка').waitFor()
    await page.getByRole('tab', { name: /Все/ }).click()
    await page.getByText('Claude сводка').waitFor()
    if (shots) await page.screenshot({ path: `${shots}/jobs-${viewport.width}.png` })

    // новое задание: сверху сразу агент и аккаунт (OpenRouter), внизу — только модель провайдера
    await page.getByRole('button', { name: 'Новое' }).click()
    assert.equal(await page.getByText('Аккаунт', { exact: true }).count(), 0)
    await page.getByRole('button', { name: 'OpenRouter', exact: true }).click()
    await page.getByText('Sonoma', { exact: true }).waitFor()
    assert.equal(await page.getByRole('button', { name: 'По умолчанию', exact: true }).count(), 0)
    await page.getByRole('button', { name: 'Codex', exact: true }).click()
    await page.getByRole('button', { name: 'Claude', exact: true }).waitFor()
    if (shots) await page.screenshot({ path: `${shots}/editor-${viewport.width}.png` })
    await page.getByRole('button', { name: 'Отмена' }).click()

    // запуски открываются из задания и ведут обратно к нему
    await page.getByRole('button', { name: /Запуски \(2\)/ }).click()
    await page.getByText(/сегодня в|вчера|\d{2}:\d{2}/).first().waitFor()
    await page.locator('button', { hasText: 'Результат задания' }).first().click()
    await page.getByText('Результат запуска 1').waitFor()
    if (mobile) {
      const tabs = page.locator('.md\\:hidden button[data-active]')
      assert.equal(await tabs.count(), 2)
      await tabs.nth(1).click()
      await page.getByText('Результат запуска 2').waitFor()
      if (shots) await page.screenshot({ path: `${shots}/run-${viewport.width}.png` })
      await page.getByRole('button', { name: 'Все задания' }).click()
    } else {
      const link = page.getByRole('button', { name: 'Задание «Codex контент»' })
      await link.waitFor()
      assert.equal(await nav.getByText(/Запуск задания/).count(), 0)
      if (shots) await page.screenshot({ path: `${shots}/run-${viewport.width}.png` })
      await link.click()
    }
    await page.getByText('Claude сводка').waitFor()
    assert.deepEqual(errors, [])
    await context.close()
  }
  console.log('jobs smoke: ok')
} finally {
  await browser.close()
}
