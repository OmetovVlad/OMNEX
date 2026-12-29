// Таблицы в чате: слова не рвутся по буквам, широкая таблица прокручивается внутри себя.
// Запуск: npm run dev, затем node scripts/test-chat-tables.mjs [папка для снимков]
// TEST_BROWSER=webkit проверяет на движке iPhone. Запросы к API подменены, настоящий сервер не нужен.
import { chromium, webkit } from 'playwright-core'

const base = process.env.TEST_ORIGIN || 'http://127.0.0.1:5173'
const shots = process.argv[2]
const sid = 'chat-tables-test'

const tables = {
  'движки': `| | Цена | Для этой игры |
|---|---|---|
| **Godot** | Бесплатно, без роялти | Лёгкий, стилизованного 3D хватает. Сцены и код хранятся текстом, поэтому я смогу править их напрямую |
| **Unreal** | [5% с дохода свыше $1 млн](https://example.com/a) | Лучший для фотореализма, но тяжелее в одиночку |
| **Unity** | [Бесплатно до $200 тыс. в год](https://example.com/b), дальше Pro от $2310 в год | Много готовых ассетов. Для консолей нужна Pro |`,
  'стиль': `| | Аркадный автомат | Старый компьютер (Neverwake) |
|---|---|---|
| Картинка | Яркая, крупные спрайты | 3–4 приглушённых цвета, штриховка точками |
| Темп | Быстрый, на реакцию | Медленный, с текстом и паузами |
| Для хоррора | Сложнее напугать | Темнота и недосказанность работают на страх |`,
  'много колонок': `| Вариант | Стоимость | Производительность | Поддержка | Что ещё важно знать |
|---|---:|:---:|---|---|
| Первый | 1 200 ₽ | Высокая, хватает на пять пользователей одновременно | Круглосуточная, отвечают за десять минут | Нужна отдельная настройка сервера перед запуском |
| Второй | 900 ₽ | Средняя | Только по будням | Работает сразу, но без резервного копирования |`,
  'длинные пути': `| Файл | Зачем |
|---|---|
| \`D:\\Projects\\claude-web\\frontend\\src\\components\\scenarios\\ScenarioEditor.tsx\` | Редактор сценариев |
| https://example.com/very/long/path/without/any/spaces/0123456789abcdef0123456789abcdef | Адрес |`,
  'маленькая': `| Да | Нет |
|---|---|
| 1 | 2 |`,
}
const text = Object.entries(tables).map(([name, table]) => `### ${name}\n\n${table}`).join('\n\n')

const webkitRun = process.env.TEST_BROWSER === 'webkit'
const browser = webkitRun ? await webkit.launch() : await chromium.launch({ channel: 'msedge' })
const failures = []
try {
  for (const width of [320, 390, 1280]) {
    const check = (ok, message) => { if (!ok) failures.push(`${width}px: ${message}`) }
    const mobile = width < 700
    const context = await browser.newContext({ viewport: { width, height: 844 }, deviceScaleFactor: 2, ...(mobile ? { isMobile: true, hasTouch: true } : {}) })
    const page = await context.newPage()
    page.setDefaultTimeout(10000)
    await page.route(/telegram-web-app\.js/, (route) => route.fulfill({ contentType: 'text/javascript', body: '' }))
    await page.route('**/api/**', (route) => new URL(route.request().url()).pathname === '/api/auth/me'
      ? route.fulfill({ json: { authenticated: false, totp: false } })
      : route.fulfill({ status: 404, json: { detail: 'Нет в тесте' } }))
    await page.goto(base)
    await page.getByRole('button', { name: 'Войти', exact: true }).waitFor()
    await page.waitForLoadState('networkidle')
    await page.evaluate(async ({ sid, text }) => {
      const { useStore } = await import('/src/store.ts')
      const cwd = 'D:/Projects/demo'
      const view = { sid, engine: 'claude', cwd, folder: cwd, seq: 0, loaded: true, items: [{ kind: 'text', id: 'a1', text }],
        prefs: { model: null, mode: 'acceptEdits', effort: null }, state: { running: false, queued: 0, model: null, started: null } }
      useStore.setState({ auth: 'in', conn: 'online', current: sid, views: { [sid]: view }, engine: 'claude', sessions: [], limits: {}, activeTool: null })
    }, { sid, text })
    await page.locator('.chat-scroll .md table').first().waitFor()
    await page.evaluate(() => document.fonts.ready)
    await page.waitForTimeout(300)

    const report = await page.locator('.chat-scroll .md table').evaluateAll((els) => els.map((table) => {
      const broken = []
      const walker = document.createTreeWalker(table, NodeFilter.SHOW_TEXT)
      while (walker.nextNode()) {
        const node = walker.currentNode
        for (const { 0: word, index } of node.data.matchAll(/[\p{L}\p{N}]+/gu)) {
          const range = document.createRange()
          range.setStart(node, index)
          range.setEnd(node, index + word.length)
          const lines = new Set([...range.getClientRects()].filter((r) => r.width).map((r) => Math.round(r.top)))
          if (lines.size > 1) broken.push(word)
        }
      }
      const tall = Math.max(...[...table.rows].map((row) => row.getBoundingClientRect().height))
      return { broken, tall, client: table.clientWidth, scroll: table.scrollWidth, parent: table.parentElement.clientWidth }
    }))
    Object.keys(tables).forEach((name, i) => {
      const t = report[i]
      console.log(`${width}px ${name}: видно ${t.client}, всего ${t.scroll}, высокая строка ${Math.round(t.tall)}${t.broken.length ? `, разорвано: ${t.broken.join(', ')}` : ''}`)
      // Адрес и путь длиннее колонки разрываются намеренно.
      if (name !== 'длинные пути') check(!t.broken.length, `«${name}»: слова разорваны — ${t.broken.join(', ')}`)
      check(t.client <= t.parent, `«${name}»: таблица шире сообщения`)
    })
    check(report[4].scroll <= report[4].client, 'маленькая таблица прокручивается')
    const chat = await page.locator('.chat-scroll').evaluate((el) => el.scrollWidth - el.clientWidth)
    check(chat <= 0, `лента чата прокручивается вбок на ${chat}px`)
    // Палец по широкой таблице прокручивает её и не открывает боковую панель (касания умеет только Chromium).
    if (mobile && !webkitRun) {
      const wide = page.locator('.chat-scroll .md table').nth(2)
      await wide.evaluate((el) => el.scrollIntoView({ block: 'center' }))
      const box = await wide.boundingBox()
      const cdp = await context.newCDPSession(page)
      const y = box.y + 40
      const swipe = async (from, to) => {
        await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x: from, y }] })
        for (let i = 1; i <= 12; i++) {
          await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x: from + (to - from) * i / 12, y }] })
          await page.waitForTimeout(16)
        }
        await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
        await page.waitForTimeout(500)
        return wide.evaluate((el) => el.scrollLeft)
      }
      const drawer = () => page.evaluate(() => document.documentElement.classList.contains('scroll-locked'))
      const left = await swipe(width - 60, 60)
      check(left > 80, `широкая таблица не прокрутилась пальцем: ${left}px`)
      const back = await swipe(60, width - 60)
      check(back < left, `таблица не вернулась назад: ${back}px`)
      check(!await drawer(), 'свайп по таблице открыл боковую панель')
      console.log(`${width}px свайп: ${Math.round(left)} → ${Math.round(back)}`)
    }
    if (shots) {
      const all = page.locator('.chat-scroll .md table')
      for (let i = 0; i < await all.count(); i++) await all.nth(i).screenshot({ path: `${shots}/table-${width}-${i}.png` })
      await all.first().evaluate((el) => el.scrollIntoView({ block: 'center' }))
      await page.screenshot({ path: `${shots}/chat-${width}.png` })
    }
    await context.close()
  }
} finally {
  await browser.close()
}
if (failures.length) { console.error('ОШИБКИ:\n' + failures.join('\n')); process.exit(1) }
console.log('Таблицы в порядке')
