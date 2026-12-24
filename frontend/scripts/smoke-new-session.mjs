// Run backend/scripts/conversation_smoke_server.py first. Uses only temporary chats and fake agents.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const browser = await chromium.launch({ channel: process.env.TEST_CHANNEL || 'msedge', headless: true })
const runId = Date.now()
try {
  for (const viewport of [{ width: 1280, height: 900 }, { width: 390, height: 844 }]) {
    const context = await browser.newContext({ viewport })
    const page = await context.newPage()
    const errors = []
    page.on('pageerror', error => errors.push(error.message))
    await page.goto('http://127.0.0.1:8792/test-login')
    await page.locator('textarea').waitFor()
    const projects = await (await page.request.get('http://127.0.0.1:8792/api/projects')).json()
    const project = projects[0].folders[0].path

    const create = async engine => {
      await page.getByRole('button', { name: 'Агент для следующего сообщения' }).click()
      await page.getByRole('menuitem', { name: engine === 'codex' ? 'Codex' : 'Claude', exact: true }).click()
      await page.waitForFunction(value => document.querySelector('textarea')?.placeholder.includes(value), engine === 'codex' ? 'Codex' : 'Claude')
      if (viewport.width < 768) await page.locator('header button').first().click()
      const previousUrl = page.url()
      await page.getByRole('button', { name: 'Новая сессия', exact: true }).click()
      await page.waitForURL(url => url.href !== previousUrl)
      await page.getByRole('button', { name: 'Папка или проект сессии' }).filter({ hasText: 'Выбрать папку' }).waitFor()
      assert.equal(await page.getByRole('button', { name: 'Папка или проект сессии' }).textContent(), 'Выбрать папку')
      assert.equal(await page.getByRole('menu').count(), 0)
      return page.url().split('/s/')[1]
    }

    for (const engine of ['claude', 'codex']) {
      const sid = await create(engine)
      const text = page.locator('textarea')
      const message = `Unassigned ${engine} ${viewport.width} ${runId}`
      await text.fill(message)
      await page.getByRole('button', { name: 'Папка или проект сессии' }).click()
      await page.getByRole('menuitemradio', { name: 'Без папки', exact: true }).waitFor()
      assert.equal(await page.getByRole('menuitemradio', { name: 'Без папки', exact: true }).getAttribute('aria-checked'), 'true')
      // A project can be selected and removed without changing the chat or its text.
      const selected = page.waitForResponse(r => r.url().endsWith(`/api/sessions/${sid}/folder`) && r.request().method() === 'PATCH')
      await page.getByRole('menuitemradio').filter({ hasNotText: 'Без папки' }).first().click()
      assert.equal((await selected).status(), 200)
      await page.waitForFunction(() => !document.querySelector('[aria-label="Папка или проект сессии"]')?.hasAttribute('disabled'))
      assert.equal(await text.inputValue(), message)
      assert(page.url().endsWith(sid))
      await page.getByRole('button', { name: 'Папка или проект сессии' }).click()
      await page.getByRole('textbox', { name: 'Поиск папки или проекта' }).fill('no-matching-project')
      await page.getByText('Ничего не найдено', { exact: true }).waitFor()
      await page.getByRole('menuitemradio', { name: 'Без папки', exact: true }).click()
      await page.getByRole('button', { name: 'Папка или проект сессии' }).filter({ hasText: 'Выбрать папку' }).waitFor()
      assert.equal(await text.inputValue(), message)
      await page.reload()
      await page.getByRole('button', { name: 'Папка или проект сессии' }).waitFor()
      assert.equal(await text.inputValue(), message)
      await page.getByRole('button', { name: 'Отправить', exact: true }).click()
      await page.getByText('reply completed', { exact: true }).waitFor()
      // Фаза 2: папку можно сменить и после первого сообщения. На телефоне — из меню чата в панели.
      const folderButton = page.getByRole('button', { name: 'Папка или проект сессии' })
      if (viewport.width < 768) assert.equal(await folderButton.count(), 0)
      else {
        await folderButton.filter({ hasText: 'Без папки' }).waitFor()
        assert.equal(await folderButton.isDisabled(), false)
      }
      const list = await (await page.request.get('http://127.0.0.1:8792/api/sessions')).json()
      const saved = list.find(session => session.id === sid)
      assert.equal(saved.folder, null)
      assert.equal(saved.engine, engine)
      assert(saved.cwd.includes('chats'))
      // Фаза 2: папку у чата с сообщениями тоже можно сменить — сессия переносится в новую папку.
      const moved = await page.request.patch(`http://127.0.0.1:8792/api/sessions/${sid}/folder`, { data: { cwd: project } })
      assert.equal(moved.status(), 200)
      assert.equal((await moved.json()).folder, project)
      const back = await page.request.patch(`http://127.0.0.1:8792/api/sessions/${sid}/folder`, { data: { cwd: null, projectId: null } })
      assert.equal(back.status(), 200)
      assert.equal((await back.json()).folder, null)
      await page.reload()
      await page.getByText('reply completed', { exact: true }).waitFor()
      if (viewport.width < 768) await page.locator('header button').first().click()
      await page.locator('nav').getByText(message, { exact: true }).waitFor()
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false)
      if (viewport.width < 768) await page.locator('aside.app-sidebar').getByRole('button').filter({ hasText: message }).click()
    }

    const omitted = await page.request.post('http://127.0.0.1:8792/api/sessions', { data: {} })
    assert.equal(omitted.status(), 200)
    const unassigned = await omitted.json()
    assert.equal(unassigned.folder, null)
    const invalid = await page.request.patch(`http://127.0.0.1:8792/api/sessions/${unassigned.id}/folder`, { data: { cwd: 'Z:\\missing-project' } })
    assert.equal(invalid.status(), 400)
    await page.request.delete(`http://127.0.0.1:8792/api/sessions/${unassigned.id}`)
    const deleted = await page.request.patch(`http://127.0.0.1:8792/api/sessions/${unassigned.id}/folder`, { data: { cwd: null } })
    assert.equal(deleted.status(), 404)
    const assigned = await page.request.post('http://127.0.0.1:8792/api/sessions', { data: { cwd: project } })
    assert.equal(assigned.status(), 200)
    assert.equal((await assigned.json()).folder, project)
    assert.deepEqual(errors, [])
    console.log(`New sessions ${viewport.width}px: both agents, folder selection, reload and history passed`)
    await context.close()
  }
} finally {
  await browser.close()
}
