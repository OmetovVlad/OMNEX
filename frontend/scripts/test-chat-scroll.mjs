// Офлайн-проверка прокрутки ленты чата, пока агент пишет ответ.
// npm run dev, затем node scripts/test-chat-scroll.mjs
// Жест вверх должен оставлять ленту на месте, даже небольшой и посреди потока текста;
// возврат к самому низу снова включает слежение; своё сообщение возвращает вниз.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const base = process.env.TEST_ORIGIN || 'http://127.0.0.1:5173'
const sid = 'chat-scroll-test'
const para = (i) => `Абзац ${i}. ` + 'Агент рассуждает о задаче и пишет подробный ответ. '.repeat(3 + (i * 7) % 15)
const history = []
for (let i = 0; i < 30; i++) {
  history.push({ kind: 'user', id: `u${i}`, text: `Вопрос ${i}`, images: 0 })
  history.push({ kind: 'text', id: `t${i}`, text: [para(i), para(i + 1), para(i + 2)].join('\n\n') })
}
history.push({ kind: 'thinking', id: 'live-think', text: 'Думаю…', streaming: true })
history.push({ kind: 'text', id: 'live', text: 'Начинаю отвечать.', streaming: true })

const browser = await chromium.launch({ channel: process.env.TEST_CHANNEL || 'msedge' })
const failures = []
try {
  for (const label of ['компьютер', 'телефон', 'iOS']) {
    const mobile = label !== 'компьютер'
    const pageScroll = label === 'iOS'
    const context = await browser.newContext(mobile
      ? { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, deviceScaleFactor: 3 }
      : { viewport: { width: 1280, height: 900 } })
    const page = await context.newPage()
    page.setDefaultTimeout(5000)
    const errors = []
    page.on('pageerror', (e) => errors.push(e.message))
    await page.route('**/api/**', (route) => {
      const url = new URL(route.request().url())
      if (url.pathname === '/api/auth/me') return route.fulfill({ json: { authenticated: false, totp: false } })
      if (url.pathname === '/api/jobs') return route.fulfill({ json: { tasks: [], status: { state: 'idle' }, found: true } })
      return route.abort()
    })
    await page.route('https://telegram.org/**', route => route.abort())
    if (pageScroll) await page.addInitScript(() => {
      const supports = CSS.supports.bind(CSS)
      CSS.supports = (...args) => args[0] === '-webkit-touch-callout' || supports(...args)
    })
    await page.goto(base)
    await page.getByRole('button', { name: 'Войти', exact: true }).waitFor()
    await page.evaluate(async ({ sid, items }) => {
      const { useStore } = await import('/src/store.ts')
      const view = { sid, engine: 'claude', cwd: 'D:/Projects/demo', seq: 0, loaded: true, items,
        prefs: { model: null, mode: 'acceptEdits', effort: null }, state: { running: true, queued: 0, model: null, started: Date.now() } }
      useStore.setState({ auth: 'in', conn: 'online', current: sid, views: { [sid]: view }, engine: 'claude', sessions: [], limits: {} })
      // «поток» ответа: дописываем текст в последний элемент, как это делает сервер
      window.__stream = (chunk) => useStore.setState((s) => {
        const v = s.views[sid]
        const last = v.items.at(-1)
        return { views: { ...s.views, [sid]: { ...v, items: [...v.items.slice(0, -1), { ...last, text: last.text + chunk }] } } }
      })
      // как sendMessage: сначала в ленте появляется своё сообщение, ответ приходит позже
      const append = (item) => useStore.setState((s) => {
        const v = s.views[sid]
        return { views: { ...s.views, [sid]: { ...v, items: [...v.items, item] } } }
      })
      window.__item = (i) => append({ kind: 'text', id: `extra${i}-${Date.now()}`, text: `Новый элемент ${i}`, streaming: true })
      window.__send = (text) => {
        append({ kind: 'user', id: `pending:${Date.now()}`, text, images: 0, pending: true })
        setTimeout(() => append({ kind: 'text', id: `r${Date.now()}`, text: 'Ответ.', streaming: true }), 150)
      }
    }, { sid, items: history })

    try {
    const chat = page.locator('.chat-scroll')
    await chat.locator('.space-y-4 > div').nth(5).waitFor()
    const scroller = pageScroll ? page.locator('html') : chat
    const pos = () => scroller.evaluate((el) => ({ top: el.scrollTop, gap: el.scrollHeight - el.scrollTop - el.clientHeight }))
    // поток: каждые 40 мс новая строка, поверх — то, что делает пользователь
    const stream = (ms) => page.evaluate((ms) => new Promise((done) => {
      let n = 0
      const t = setInterval(() => window.__stream(`\n\nСтрока потока ${n++}: ещё немного текста ответа.`), 40)
      // два кадра запаса: последний React-апдейт и ResizeObserver успеют отработать до замеров
      setTimeout(() => { clearInterval(t); requestAnimationFrame(() => requestAnimationFrame(done)) }, ms)
    }), ms)
    // ждём, пока лента докатится по инерции
    const settle = async () => {
      let prev = -1
      for (let i = 0; i < 40; i++) {
        await page.waitForTimeout(150)
        const { top } = await pos()
        if (Math.abs(top - prev) < 1) return
        prev = top
      }
    }
    const box = await chat.boundingBox()
    const cx = box.x + box.width / 2, cy = pageScroll ? page.viewportSize().height / 2 : box.y + box.height / 2
    const cdp = mobile ? await context.newCDPSession(page) : null
    const touch = (type, touchPoints) => cdp.send('Input.dispatchTouchEvent', { type, touchPoints })
    // жест «вверх» на dy пикселей: колесо или палец вниз; поток идёт одновременно с жестом
    const scrollUp = async (dy) => {
      const busy = stream(600)
      if (mobile) {
        await touch('touchStart', [{ x: cx, y: cy - 150 }])
        for (let i = 1; i <= 10; i++) { await touch('touchMove', [{ x: cx, y: cy - 150 + dy * i / 10 }]); await page.waitForTimeout(16) }
        await touch('touchEnd', [])
      } else {
        await page.mouse.move(cx, cy)
        for (let i = 0; i < 4; i++) { await page.mouse.wheel(0, -dy / 4); await page.waitForTimeout(20) }
      }
      await busy
      await settle()
    }
    const check = (ok, message) => { if (!ok) failures.push(`${label}: ${message}`) }

    // 1. Пока у низа — лента идёт за ответом
    await stream(800)
    check((await pos()).gap < 4, `лента не идёт за ответом у низа (gap ${(await pos()).gap})`)

    // 2. Небольшой жест вверх посреди потока: лента остаётся там, куда ушли
    await scrollUp(60)
    const after = await pos()
    check(after.gap > 30, `небольшой жест вверх вернуло к низу (gap ${after.gap})`)
    await stream(1500)
    const later = await pos()
    check(Math.abs(later.top - after.top) < 2, `лента уехала, пока агент пишет: ${after.top} → ${later.top}`)
    check(later.gap > after.gap + 100, `ответ не дописывается ниже (gap ${after.gap} → ${later.gap})`)
    check(await page.getByRole('button', { name: 'К последнему сообщению' }).isVisible(), 'нет кнопки «вниз», хотя ответ ушёл ниже')

    // 3. Крупный жест вверх — тоже стоим
    await scrollUp(500)
    const far = await pos()
    await stream(1000)
    check(Math.abs((await pos()).top - far.top) < 2, 'после крупного жеста вверх лента уехала')

    // 3б. Пока читаем выше, агент добавляет новые элементы: лента стоит, верх окна не пропадает
    const firstText = () => chat.locator('.space-y-4 > div').first().evaluate((d) => d.textContent.slice(0, 40))
    const first0 = await firstText(), top0 = (await pos()).top
    for (let i = 0; i < 6; i++) { await page.evaluate((i) => window.__item(i), i); await page.waitForTimeout(60) }
    await page.waitForTimeout(200)
    check(Math.abs((await pos()).top - top0) < 2, `новые элементы сдвинули ленту: ${top0} → ${(await pos()).top}`)
    check(await firstText() === first0, 'новые элементы вытолкнули верх окна, пока читаем выше')

    // 4. Кнопка «вниз» снова включает слежение
    await page.getByRole('button', { name: 'К последнему сообщению' }).click()
    await page.waitForTimeout(800)
    await stream(800)
    check((await pos()).gap < 4, `после кнопки «вниз» лента не идёт за ответом (gap ${(await pos()).gap})`)

    // 5. Ушли вверх, затем сами докрутили до самого низа — снова идём за ответом
    await scrollUp(300)
    if (mobile) {
      await touch('touchStart', [{ x: cx, y: cy + 200 }])
      for (let i = 1; i <= 10; i++) { await touch('touchMove', [{ x: cx, y: cy + 200 - 400 * i / 10 }]); await page.waitForTimeout(16) }
      await touch('touchEnd', [])
      await page.waitForTimeout(1200)
      await scroller.evaluate((el) => { el.scrollTop = el.scrollHeight }) // докатываем остаток, если инерция короче
    } else {
      await page.mouse.move(cx, cy)
      for (let i = 0; i < 10; i++) { await page.mouse.wheel(0, 400); await page.waitForTimeout(30) }
    }
    await page.waitForTimeout(400)
    await stream(800)
    check((await pos()).gap < 4, `после возврата к низу лента не идёт за ответом (gap ${(await pos()).gap})`)

    // 6. Своё сообщение возвращает к низу, даже если читали выше
    await scrollUp(400)
    await page.evaluate(() => window.__send('Новый вопрос'))
    await page.waitForTimeout(300)
    await stream(500)
    check((await pos()).gap < 4, `после отправки сообщения лента не у низа (gap ${(await pos()).gap})`)

    // 7. Ветка страницы (эмуляция Safari) с открытой клавиатурой: плавный сдвиг видимой
    // области при чтении не должен менять нижний отступ и высоту документа, обрезать
    // scrollTop и возвращать пользователя к низу ленты
    if (pageScroll) {
      const field = page.locator('.composer textarea')
      await field.focus()
      await page.evaluate(() => {
        Object.defineProperties(visualViewport, {
          height: { configurable: true, value: 430 },
          offsetTop: { configurable: true, value: 0 },
        })
        visualViewport.dispatchEvent(new Event('resize'))
      })
      await page.locator('.composer-dock.keyboard-open').waitFor()
      // стабилизация у нижней границы: лента докатана до конца
      await page.waitForFunction(() => {
        const doc = document.scrollingElement
        return scrollY > 0 && doc.scrollHeight - scrollY - doc.clientHeight < 2
      })
      await settle()
      // небольшой жест чтения вверх и явная позиция в 80 px от низа: слежение уже выключено
      await scrollUp(60)
      await scroller.evaluate((el) => { el.scrollTop = el.scrollHeight - el.clientHeight - 80 })
      const placed = await pos()
      check(Math.abs(placed.gap - 80) <= 1, `не удалось встать на 80 px от низа перед серией (gap ${placed.gap})`)
      // серия кадров: плавный сдвиг offsetTop при неизменной высоте видимой области
      const drift = await page.evaluate(async (offsets) => {
        const doc = document.scrollingElement
        const startHeight = doc.scrollHeight, startTop = doc.scrollTop
        let maxHeightDrift = 0, maxTopDrift = 0
        for (const offset of offsets) {
          Object.defineProperty(visualViewport, 'offsetTop', { configurable: true, value: offset })
          visualViewport.dispatchEvent(new Event('scroll'))
          await new Promise(done => requestAnimationFrame(() => done()))
          maxHeightDrift = Math.max(maxHeightDrift, Math.abs(doc.scrollHeight - startHeight))
          maxTopDrift = Math.max(maxTopDrift, Math.abs(doc.scrollTop - startTop))
        }
        return { startTop, maxHeightDrift, maxTopDrift }
      }, [40, 110, 180, 120, 40, 0])
      check(drift.maxHeightDrift <= 1, `сдвиг видимой области при клавиатуре меняет высоту документа (отклонение до ${drift.maxHeightDrift}px)`)
      check(drift.maxTopDrift <= 1, `сдвиг видимой области при клавиатуре двигает scrollTop (отклонение до ${drift.maxTopDrift}px)`)
      await settle()
      check(Math.abs((await pos()).top - drift.startTop) < 2, `позиция не сохранилась после серии сдвигов: ${drift.startTop} → ${(await pos()).top}`)
      await stream(400)
      const glued = await pos()
      check(Math.abs(glued.top - drift.startTop) < 2, `лента прилипла к низу во время потока: ${drift.startTop} → ${glued.top}`)
      await page.evaluate(() => {
        delete visualViewport.height
        delete visualViewport.offsetTop
        visualViewport.dispatchEvent(new Event('resize'))
      })
      await field.blur()
    }

    check(errors.length === 0, `ошибки страницы: ${errors.join('; ')}`)
    } catch (e) {
      failures.push(`${label}: ${e.message.split('\n')[0]}`)
    }
    await context.close()
  }
} finally {
  await browser.close()
}
if (failures.length) {
  console.error('ПРОВАЛ:\n- ' + failures.join('\n- '))
  process.exit(1)
}
console.log('ok: прокрутка ленты чата при потоке ответа (компьютер и телефон)')
