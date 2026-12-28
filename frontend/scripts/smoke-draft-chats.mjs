// Run backend/scripts/conversation_smoke_server.py first. Only temporary chats and fake agents.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const origin = 'http://127.0.0.1:8792'
const browser = await chromium.launch({ channel: process.env.TEST_CHANNEL || 'msedge', headless: true })
try {
  for (const width of [390, 1280]) {
    const mobile = width < 768
    const context = await browser.newContext({ viewport: { width, height: 844 }, isMobile: mobile, hasTouch: mobile })
    const page = await context.newPage()
    page.setDefaultTimeout(7000)
    const errors = []
    page.on('pageerror', error => errors.push(error.message))
    await page.route('https://telegram.org/**', route => route.abort())
    await page.goto(origin + '/test-login')
    const text = page.locator('textarea')
    const folder = page.getByRole('button', { name: 'Папка или проект сессии' })
    const nav = page.locator('aside.app-sidebar nav')
    const row = title => nav.locator('button').filter({ hasText: title })
    const menu = async () => {
      if (!mobile || await page.locator('.drawer-backdrop').count()) return
      await page.getByRole('button', { name: 'Меню', exact: true }).click()
    }
    const expand = async () => {
      if (!mobile) return
      const button = page.getByRole('button', { name: 'Действия и настройки сообщения' })
      if (await button.getAttribute('aria-expanded') !== 'true') await button.click()
    }
    const sid = () => page.url().split('/s/')[1]
    const open = async (title, id) => {
      await menu()
      // Пока серверный список не догнал черновик, строка чата может встретиться дважды — id у них один.
      await row(title).first().click()
      await page.waitForURL(url => url.hash === '#/s/' + id)
    }
    const send = () => page.getByRole('button', { name: 'Отправить', exact: true }).click()
    await text.waitFor()
    const [{ name, folders: [{ path: cwd }] }] = await (await page.request.get(origin + '/api/projects')).json()
    const create = async () => (await (await page.request.post(origin + '/api/sessions', { data: { cwd } })).json()).id
    const start = await create()
    const old = await create()
    const prefix = 'Дело ' + width
    const first = 'История ' + width
    // Simulate the old shared index, including stale empty tabs and one real local draft.
    await page.evaluate(({ cwd, start, old, prefix }) => {
      sessionStorage.clear()
      localStorage.setItem('drafts', JSON.stringify({ blank1: cwd, blank2: cwd, [start]: cwd, [old]: cwd }))
      sessionStorage.setItem('draft:' + old, prefix)
      history.replaceState(null, '', '#/s/' + start)
    }, { cwd, start, old, prefix })
    await page.reload()
    await expand()
    await folder.waitFor()
    // Пустой черновик — только активный чат, в списке строки не занимает.
    assert.equal(await row('Новый чат').count(), 0)
    await text.fill(first)
    await send()
    await page.getByText('reply completed', { exact: true }).waitFor()
    await open(prefix, old)
    assert.equal(await text.inputValue(), prefix)
    await text.fill('   ')
    await open(first, start)
    assert.equal(await row('Новый чат').count(), 0)
    assert.equal(await row(prefix).count(), 0)
    assert.equal(await page.locator('main .tab-pill').count(), 0, 'Над лентой нет вкладок чатов')
    if (mobile) assert.ok((await page.locator('main header').innerText()).includes(first), 'На телефоне в заголовке — название чата')

    const plus = async () => {
      await menu()
      await nav.getByTitle(`Новая сессия в проекте «${name}»`, { exact: true }).click()
    }
    const newProjectChat = async () => {
      const prev = page.url()
      await plus()
      await page.waitForURL(url => url.href !== prev)
      await expand()
      await folder.waitFor()
      assert.equal(await text.inputValue(), '')
      return sid()
    }
    // A picture by itself also makes a draft. Uploaded documents survive a reload.
    const attachmentChat = await newProjectChat()
    const fileInput = page.locator('.composer input[type=file]')
    await fileInput.setInputFiles('public/favicon-32.png')
    await page.locator('.composer img').waitFor()
    await open(first, start)
    await open('Вложения', attachmentChat)
    await page.locator('.composer img').waitFor()
    await page.locator('.composer').getByTitle('Убрать', { exact: true }).click()
    await fileInput.setInputFiles({ name: 'draft.txt', mimeType: 'text/plain', buffer: Buffer.from('document') })
    await row('Вложения').waitFor({ state: 'attached' })
    await open(first, start)
    await page.reload()
    await page.getByText('reply completed', { exact: true }).waitFor()
    await open('Вложения', attachmentChat)
    await page.locator('.composer').getByText('draft.txt').waitFor()
    await page.locator('.composer').getByTitle('Убрать', { exact: true }).click()
    await open(first, start)
    assert.equal(await row('Вложения').count(), 0)

    const draft = await newProjectChat()
    await plus()
    assert.equal(sid(), draft)
    assert.equal(await row('Новый чат').count(), 0)
    const body = 'План ' + width + '\n  с деталями'
    const title = 'План ' + width + ' с деталями'
    await text.fill(body)
    await row(title).locator('[aria-label="Не отправлено"]').waitFor({ state: 'attached' })
    await expand()
    await page.getByRole('button', { name: 'Агент для следующего сообщения' }).click()
    await page.getByRole('menuitem', { name: 'Codex', exact: true }).click()
    await page.getByPlaceholder(/Codex/).waitFor()
    const second = await newProjectChat()
    await text.fill('Вторая задача ' + width)
    await open(title, draft)
    assert.equal(await text.inputValue(), body)
    await open('Вторая задача ' + width, second)
    assert.equal(await text.inputValue(), 'Вторая задача ' + width)
    await text.fill('')
    await menu()
    await page.locator('aside').getByRole('button', { name: 'Новая сессия', exact: true }).click()
    await expand()
    await folder.filter({ hasText: 'Выбрать папку' }).waitFor()
    // Черновик проекта остаётся в общем списке чатов, хотя открыт новый чат без папки.
    assert.equal(await row(title).count(), 1)
    const unassigned = sid()
    const loose = 'Без проекта ' + width
    await text.fill(loose)
    await page.reload()
    await expand()
    await folder.waitFor()
    assert.equal(await text.inputValue(), loose)
    assert.match(await row(title).getAttribute('title'), /Codex/)
    await open(title, draft)
    assert.equal(await text.inputValue(), body)
    assert.equal(await row('Новый чат').count(), 0)
    await open(loose, unassigned)
    assert.equal(await text.inputValue(), loose)
    await open(title, draft)

    // Keep the worker busy and postpone the server list to exercise the gap after Send.
    assert.ok((await page.request.post(origin + '/test-hold?on=true')).ok())
    let resume
    const paused = new Promise(resolve => { resume = resolve })
    await page.route('**/api/sessions', async route => { await paused; await route.continue() })
    const question = 'Проверь ' + width
    await text.fill(question)
    await send()
    await page.getByTitle('Остановить (Esc)').waitFor()
    await open(first, start)
    assert.equal(await row(question).count(), 1)
    assert.equal(await row(question).locator('[aria-label="Не отправлено"]').count(), 0)
    await open(question, draft)
    await page.locator('.chat-scroll').getByText(question, { exact: true }).waitFor()
    await text.fill('Следующее сообщение')
    const response = page.waitForResponse(r => r.url() === origin + '/api/sessions')
    resume()
    assert.ok((await response).ok())
    assert.ok((await page.request.post(origin + '/test-hold?on=false')).ok())
    await page.getByText('reply completed', { exact: true }).waitFor()
    await open(first, start)
    await open(question, draft)
    assert.equal(await text.inputValue(), 'Следующее сообщение')
    assert.equal(await row(question).count(), 1)
    assert.equal(await page.locator('.chat-scroll').getByText(question, { exact: true }).count(), 1)
    assert.deepEqual(errors, [])
    console.log(`Draft chats ${width}px: old index, blanks, attachments, switching, Codex, reload and first send during reply passed`)
    await context.close()
  }
} finally {
  await browser.close()
}
