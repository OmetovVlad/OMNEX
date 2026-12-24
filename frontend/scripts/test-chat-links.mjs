// Ссылки и выделение текста в чате. Запуск: npm run dev, затем node scripts/test-chat-links.mjs [папка для снимков]
// Все запросы к API подменены внутри теста, настоящий сервер и модели не нужны.
import { chromium } from 'playwright-core'

const base = process.env.TEST_ORIGIN || 'http://127.0.0.1:5173'
const shots = process.argv[2]
const sid = 'chat-links-test'
const cwd = 'D:/Projects/demo'

// Стиль, который Telegram для iOS добавляет в каждое мини-приложение (WebAppWebView.swift, selectionSource).
const TELEGRAM_IOS = `var css = '*{-webkit-touch-callout:none;} :not(input):not(textarea):not([contenteditable="true"]){-webkit-user-select:none;}';
  var style = document.createElement('style'); style.type = 'text/css';
  style.appendChild(document.createTextNode(css)); document.head.appendChild(style);`

const answer = `Готово, проверил на https://test.example.com/users?id=5. Подробности — в [описании задачи](https://linear.app/demo/issue/SL-1).

Сайт «https://example.ru/карта», стенд \`https://10.0.0.5:8765\` и сам soundl.ink. Локально: http://localhost:5173/app и \`127.0.0.1:8787\`.

- правка в \`src/components/Chat.tsx:42\`, решение — [ADR 6](docs/adr/0006.md)
- полный путь \`D:\\Projects\\demo\\report.md\` и [стенд](/D:/Projects/demo/stand.html:12)
- не ссылки: \`README.md\`, \`System.IO\`, \`npm run build\`, \`com.example.app\`, версия 1.2.3

\`\`\`bash
curl https://api.example.com/v1/items
\`\`\``
const items = [
  { kind: 'user', id: 'u1', text: 'Посмотри https://blackbooksite.example.com/path?a=1&b=2, и ya.ru\nпочта me@ya.ru', images: 0 },
  { kind: 'tool', id: 't1', name: 'Bash', input: { command: 'curl https://api.example.com/health' }, result: { text: '{"url":"https://api.example.com/ok","n":1}', is_error: false } },
  { kind: 'tool', id: 't2', name: 'Edit', input: { file_path: 'D:\\Projects\\demo\\frontend\\src\\components\\Chat.tsx', old_string: 'a', new_string: 'b' }, result: { text: 'ok', is_error: false } },
  { kind: 'text', id: 'a1', text: answer },
  { kind: 'result', id: 'r1', subtype: 'success', is_error: false, duration_ms: 65000, num_turns: 3, usage: { input_tokens: 1200, output_tokens: 300 } },
  { kind: 'error', id: 'e1', text: 'Лимит исчерпан: https://chatgpt.com/settings/usage.' },
]

// Мост Telegram: из него приложение узнаёт, что открыто мини-приложением.
const TELEGRAM_BRIDGE = `window.Telegram = { WebApp: { initData: 'test', version: '8.0', colorScheme: 'light', ready() {}, expand() {},
  isVersionAtLeast: () => true, BackButton: { show() {}, hide() {}, onClick() {}, offClick() {} } } }`
const long = Array.from({ length: 40 }, (_, i) => `строка журнала ${i}`).join('\n')

const browser = await chromium.launch({ channel: 'msedge' })
const failures = []
try {
  for (const mobile of [true, false]) {
    const label = mobile ? 'телефон' : 'компьютер'
    const check = (ok, message) => { if (!ok) failures.push(`${label}: ${message}`) }
    const context = await browser.newContext({ permissions: ['clipboard-read', 'clipboard-write'], ...(mobile
      ? { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, deviceScaleFactor: 2 }
      : { viewport: { width: 1280, height: 900 } }) })
    const page = await context.newPage()
    page.setDefaultTimeout(5000)
    const errors = [], resolved = []
    page.on('pageerror', (e) => errors.push(e.message))
    page.on('console', (m) => { if (m.type() === 'error' && !/Failed to load resource|WebSocket/.test(m.text())) errors.push(m.text()) })
    await page.route(/telegram-web-app\.js/, (route) => route.fulfill({ contentType: 'text/javascript', body: mobile ? TELEGRAM_BRIDGE : '' }))
    await page.route('**/api/**', (route) => {
      const url = new URL(route.request().url()), path = url.searchParams.get('path')
      if (url.pathname === '/api/auth/me') return route.fulfill({ json: { authenticated: false, totp: false } })
      if (url.pathname === '/api/fs/resolve') {
        resolved.push(path)
        // файл лежит не в папке чата, а в подпапке, которую агент уже открывал
        if (/frontend[\\/]src/.test(path)) return route.fulfill({ json: { path, dir: false, parent: path.replace(/[\\/][^\\/]+$/, '') } })
      }
      return route.fulfill({ status: 404, json: { detail: 'Файл или папка не найдены' } })
    })
    // телефон открывает WebApp не по localhost: имя другое, сервер тот же
    const origin = mobile ? base.replace(/\/\/(?:127\.0\.0\.1|localhost)/, '//phone.localhost') : base
    await page.goto(origin)
    await page.getByRole('button', { name: 'Войти', exact: true }).waitFor()
    await page.waitForLoadState('networkidle') // вход через Telegram отвечает отказом с задержкой
    const show = (list, running = false) => page.evaluate(async ({ sid, cwd, list, running }) => {
      const { useStore } = await import('/src/store.ts')
      const view = { sid, engine: 'claude', cwd, folder: cwd, seq: 0, loaded: true, items: list,
        prefs: { model: null, mode: 'acceptEdits', effort: null }, state: { running, queued: 0, model: null, started: running ? Date.now() / 1000 : null } }
      useStore.setState({ auth: 'in', conn: 'online', current: sid, views: { [sid]: view }, engine: 'claude', sessions: [], limits: {}, activeTool: null })
      window.__stream = (chunk) => useStore.setState((s) => {
        const v = s.views[sid], last = v.items.at(-1)
        return { views: { ...s.views, [sid]: { ...v, items: [...v.items.slice(0, -1), { ...last, text: last.text + chunk }] } } }
      })
      window.__tool = () => { const s = useStore.getState(); return { tool: s.activeTool, browser: s.browserRequest?.url, file: s.fileRequest?.path } }
      window.__closeTool = () => useStore.setState({ activeTool: null, browserRequest: null, fileRequest: null })
    }, { sid, cwd, list, running })
    if (mobile) await page.evaluate(TELEGRAM_IOS)
    await show(items)
    const chat = page.locator('.chat-scroll')
    await chat.locator('.md').first().waitFor()
    await page.waitForTimeout(300)
    if (shots) await page.screenshot({ path: `${shots}/chat-${mobile ? 'mobile' : 'desktop'}.png` })

    // 1. Что стало ссылкой, а что нет
    const links = await chat.locator('a').evaluateAll((els) => els.map((a) => `${a.textContent} → ${decodeURI(a.getAttribute('href'))}`))
    for (const expected of [
      'https://blackbooksite.example.com/path?a=1&b=2 → https://blackbooksite.example.com/path?a=1&b=2', 'ya.ru → https://ya.ru',
      'https://test.example.com/users?id=5 → https://test.example.com/users?id=5', 'описании задачи → https://linear.app/demo/issue/SL-1',
      'https://example.ru/карта → https://example.ru/карта', 'https://10.0.0.5:8765 → https://10.0.0.5:8765', 'soundl.ink → https://soundl.ink',
      'http://localhost:5173/app → http://localhost:5173/app', '127.0.0.1:8787 → http://127.0.0.1:8787',
      'https://api.example.com/v1/items → https://api.example.com/v1/items', 'https://chatgpt.com/settings/usage → https://chatgpt.com/settings/usage',
    ]) check(links.includes(expected), `нет ссылки ${expected}`)
    check(links.length === 11, `лишние ссылки: ${links.join(' | ')}`)
    const paths = await chat.locator('.path-link').allTextContents()
    check(paths.join('|') === 'src/components/Chat.tsx:42|D:\\Projects\\demo\\report.md', `пути: ${paths.join('|')}`)
    const chips = await chat.locator('.md button[title^="Открыть в проводнике"]').evaluateAll((els) => els.map((el) => el.title.slice(22)))
    check(chips.join('|') === 'D:/Projects/demo/docs/adr/0006.md|D:/Projects/demo/stand.html', `файлы-ссылки: ${chips.join('|')}`)
    const colors = await chat.locator('.md p').first().evaluate((p) => [getComputedStyle(p).color, getComputedStyle(p.querySelector('a')).color])
    check(colors[0] !== colors[1], 'ссылка того же цвета, что и текст')

    // 2. Вывод команды внутри свёрнутых действий
    await chat.getByRole('button', { name: /Действия · 2/ }).click()
    check(await chat.locator('[data-tool-group] a', { hasText: 'https://api.example.com/ok' }).count() === 1, 'нет ссылки в выводе команды')
    check(await chat.locator('[data-tool-group] a', { hasText: 'https://api.example.com/health' }).count() === 1, 'нет ссылки в команде')
    await chat.getByRole('button', { name: /Действия · 2/ }).click()

    // 3. Путь от подпапки находится среди файлов, которые агент открывал
    await chat.locator('.path-link').first().click()
    await page.waitForFunction(() => window.__tool().file, null, { timeout: 3000 }).catch(() => {})
    const opened = await page.evaluate(() => window.__tool())
    check(resolved[0] === 'D:/Projects/demo/src/components/Chat.tsx' && opened.file === 'D:\\Projects\\demo\\frontend\\src\\components\\Chat.tsx',
      `путь открылся не там: ${JSON.stringify({ resolved, opened })}`)
    await page.evaluate(() => window.__closeTool())

    // 4. Копирование и правка своего сообщения
    const field = page.locator('.composer textarea')
    await chat.getByRole('button', { name: 'Вставить в поле ввода' }).click()
    check((await field.inputValue()).startsWith('Посмотри https://blackbooksite'), 'сообщение не вернулось в поле ввода')
    await field.fill('')

    // 5. Выделение. Долгое нажатие эмулятор Chromium не превращает в выделение даже на пустой странице,
    // поэтому выделяем двойным щелчком: запрет user-select он соблюдает так же.
    const paragraph = chat.locator('.md p').first()
    const pick = async (target) => {
      await target.scrollIntoViewIfNeeded()
      const box = await target.boundingBox()
      await page.mouse.dblclick(box.x + 25, box.y + 12)
    }
    const selected = () => page.evaluate(() => String(getSelection()).trim())
    await pick(paragraph)
    await page.waitForTimeout(400)
    check(await selected() === 'Готово', `текст не выделяется: «${await selected()}»`)
    if (shots) await page.screenshot({ path: `${shots}/select-${mobile ? 'mobile' : 'desktop'}.png` })
    await page.getByRole('button', { name: 'Цитировать' }).click()
    check(await field.inputValue() === '> Готово\n\n', `цитата: ${JSON.stringify(await field.inputValue())}`)
    check(await selected() === '', 'после цитаты выделение осталось')
    await field.fill('')
    await field.blur()
    await pick(paragraph)
    await page.getByRole('button', { name: 'Копировать', exact: true }).click()
    check(await page.evaluate(() => navigator.clipboard.readText()) === 'Готово', 'выделенное не скопировалось')
    await page.getByRole('toolbar', { name: 'Выделенный текст' }).waitFor({ state: 'detached' })
    // выделение через ссылку и путь копирует весь текст абзаца, без пропусков
    const copied = await chat.locator('.md li').first().evaluate((li) => { getSelection().selectAllChildren(li); const t = String(getSelection()); getSelection().removeAllRanges(); return t })
    check(copied.includes('src/components/Chat.tsx:42') && copied.includes('ADR 6'), `путь или файл выпал из выделения: ${copied}`)

    // 6. localhost с другого устройства открывается во встроенном браузере
    await page.evaluate(() => window.__closeTool())
    const local = chat.locator('a', { hasText: 'http://localhost:5173/app' })
    if (mobile) {
      await local.click()
      check((await page.evaluate(() => window.__tool())).tool === 'browser', 'localhost с телефона не открыл встроенный браузер')
      await page.evaluate(() => window.__closeTool())
    } else {
      const popup = context.waitForEvent('page', { timeout: 3000 }).catch(() => null)
      await local.click()
      check(!!await popup, 'на самом ПК localhost должен открываться в этом браузере')
    }

    // 7. Пока агент пишет, выделение не сбрасывается и лента не уезжает
    await show([...items, { kind: 'user', id: 'u2', text: long, images: 0 }, { kind: 'text', id: 'live', text: 'Начинаю отвечать подробно и по делу.', streaming: true }], true)
    await page.waitForTimeout(400)
    check(await chat.getByRole('button', { name: 'Показать ещё' }).isVisible(), 'длинное сообщение не свёрнуто')
    const stream = (n) => page.evaluate(async (n) => { for (let i = 0; i < n; i++) { window.__stream(i % 2 ? ` Строка ${i} ещё немного.` : `\n\nАбзац ${i}.`); await new Promise((r) => setTimeout(r, 30)) } }, n)
    const live = chat.locator('.md').last().locator('p').first()
    const top = () => chat.evaluate((el) => el.scrollTop)
    const gap = () => chat.evaluate((el) => el.scrollHeight - el.scrollTop - el.clientHeight)
    await pick(live)
    await page.waitForTimeout(300)
    const before = { text: await selected(), top: await top() }
    await stream(20)
    check(before.text === 'Начинаю' && await selected() === before.text, `поток сбросил выделение: «${before.text}» → «${await selected()}»`)
    check(Math.abs(await top() - before.top) < 2, 'лента уехала во время выделения')
    await page.evaluate(() => getSelection().removeAllRanges())
    await page.waitForFunction(() => { const el = document.querySelector('.chat-scroll'); return el.scrollHeight - el.scrollTop - el.clientHeight < 4 }, null, { timeout: 3000 }).catch(() => {})
    check(await gap() < 4, `после снятия выделения лента не догнала низ (${await gap()})`)
    check((await live.textContent()).length > 0 && (await chat.locator('.md').last().textContent()).includes('Абзац 18'), 'текст ответа не догнал поток')

    // 8. Ссылки в пишущемся ответе не пересоздаются на каждой порции
    await page.evaluate(() => window.__stream('\n\nСм. https://stable.example.com/x\n\n'))
    const kept = await chat.evaluate(async (el) => {
      const link = [...el.querySelectorAll('a')].at(-1)
      window.__stream('Ещё текст.')
      await new Promise((r) => setTimeout(r, 100))
      return link.isConnected && link.textContent === 'https://stable.example.com/x'
    })
    check(kept, 'ссылка пересоздаётся при каждой порции ответа')

    if (mobile) {
      // 9. Telegram внедрил запрет другим способом (не тот текст стиля) — лента всё равно выделяется
      await page.evaluate(() => { const s = document.createElement('style'); s.textContent = ':not(input):not(textarea):not([contenteditable="true"]) { -webkit-user-select: none }'; document.head.append(s) })
      check(await chat.locator('.md p').first().evaluate((el) => getComputedStyle(el).userSelect) === 'text', 'запасное правило CSS не работает')
      check(await chat.locator('button').first().evaluate((el) => getComputedStyle(el).userSelect) === 'none', 'кнопки не должны выделяться')
    }
    check(!errors.length, `ошибки страницы: ${errors.join('; ')}`)
    await context.close()
  }
} catch (e) {
  failures.push(e.message)
} finally { await browser.close() }
if (failures.length) {
  console.error('ПРОВАЛ:\n- ' + failures.join('\n- '))
  process.exit(1)
}
console.log('ok: ссылки, пути, выделение и цитаты в чате (телефон и компьютер)')
