// Панель под полем ввода на телефоне. Запуск: npm run dev (порт 5173), затем node scripts/test-composer-mobile.mjs
// Все запросы к API подменены внутри теста, настоящий сервер и модели не нужны.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const base = process.env.TEST_ORIGIN || 'http://127.0.0.1:5173'
const accounts = [
  { id: 'c1', engine: 'claude', name: 'Очень длинное название рабочего аккаунта', email: 'first@example.com', kind: 'system', status: 'ok', isDefault: true },
  { id: 'c2', engine: 'claude', name: 'Второй', email: 'second@example.com', kind: 'managed', status: 'ok', isDefault: false },
  { id: 'x1', engine: 'codex', name: 'Codex', email: 'codex@example.com', kind: 'system', status: 'ok', isDefault: true },
  { id: 'p1', engine: 'api', name: 'OpenRouter с длинным именем', email: null, kind: 'managed', status: 'ok', isDefault: true,
    base_url: 'https://openrouter.ai/api', models: [{ value: 'vendor/very-long-model-name-2026', displayName: 'Very Long Model Name 2026 Thinking' }] },
]
const levels = ['low', 'medium', 'high', 'xhigh', 'max']
const meta = {
  models: [{ value: 'opus', displayName: 'Opus 5.6 с очень длинным названием', supportedEffortLevels: levels }],
  codex_models: [{ value: 'default', displayName: 'По умолчанию', description: 'GPT-6.1 Sol · Codex', supportedEffortLevels: levels }],
  codex_modes: ['default', 'plan', 'acceptEdits', 'bypassPermissions'], efforts: levels,
  modes: ['default', 'acceptEdits', 'plan', 'bypassPermissions'], default_model: null, default_mode: 'default', roots: [], supports_delegation: true,
}
const limits = { windows: { five_hour: { utilization: .79, resetsAt: null }, seven_day: { utilization: .34, resetsAt: null } }, updated: Date.now() / 1000 }
const resets = { available: 2, cooldownUntil: null, updated: Date.now() / 1000, grants: [{
  id: 'full', type: 'full', clears: ['five_hour'], label: 'Full reset', left: 2, total: 2, startsAt: null,
  endsAt: Date.now() / 1000 + 86400, usableNow: true, requiresLimit: false, unavailable: null,
}] }

const view = (change = {}) => ({
  sid: 'composer-test', cwd: 'D:/Projects/claude-web', folder: 'D:/Projects/claude-web', engine: 'claude', seq: 0, loaded: true,
  items: [{ id: 'u', kind: 'user', text: 'Проверка панели', images: 0 }],
  prefs: { model: 'opus', mode: 'bypassPermissions', effort: 'high' },
  state: { running: false, queued: 0, model: null, started: null },
  accounts: { claude: 'c1', codex: 'x1', api: 'p1' },
  ...change,
})

/** Всё, что проверяется по геометрии .composer. */
function measure(page) {
  return page.evaluate(() => {
    const composer = document.querySelector('.composer')
    const box = composer.getBoundingClientRect()
    const buttons = [...composer.querySelectorAll('button')].map((el) => {
      const r = el.getBoundingClientRect()
      // Область касания проверяется настоящим попаданием: она включает псевдоэлемент чипа.
      const x = r.left + r.width / 2
      const y = r.top + r.height / 2
      const touch = [-21, 21].every(d => el.contains(document.elementFromPoint(x, y + d)) &&
        el.contains(document.elementFromPoint(x + d, y)))
      return {
        name: el.getAttribute('aria-label') || el.title || el.textContent.trim(),
        left: r.left, right: r.right, top: r.top, bottom: r.bottom, width: r.width, height: r.height,
        disabled: el.disabled, touch, inside: r.left >= box.left - .5 && r.right <= box.right + .5,
      }
    })
    const rows = [...composer.querySelectorAll('div')].filter((el) => getComputedStyle(el).display === 'flex' && el.querySelector('button'))
    return { buttons, overflow: rows.filter((el) => el.scrollWidth > el.clientWidth + 1).map((el) => el.className) }
  })
}

// На iPhone браузер двигает видимую область, оставляя высоту документа прежней.
// Проверяем именно прокрутку страницы, без замены CSS или размеров оболочки.
async function checkSafariFeed(page) {
  const field = page.locator('.composer textarea')
  const atBottom = () => page.waitForFunction(() => {
    const doc = document.scrollingElement
    const last = document.querySelector('.chat-scroll .space-y-4 > div:last-child')
    if (!(scrollY > 0 && doc.scrollHeight - scrollY - doc.clientHeight < 2)) return false
    // Конец ленты должен быть действительно виден: выше поля ввода и ниже шапки.
    const end = last.getBoundingClientRect()
    return end.bottom <= document.querySelector('.composer').getBoundingClientRect().top &&
      end.bottom > document.querySelector('header').getBoundingClientRect().bottom
  })
  await atBottom()
  for (const theme of ['dark', 'light']) {
    const result = await page.evaluate(theme => {
      document.documentElement.dataset.theme = theme
      document.documentElement.dataset.islands = ''
      const feed = document.querySelector('.chat-scroll')
      const last = feed.querySelector('.space-y-4 > div:last-child')
      scrollBy(0, last.getBoundingClientRect().bottom - innerHeight + 3)
      return {
        scroll: getComputedStyle(feed).overflowY,
        header: document.querySelector('header').getBoundingClientRect().top,
        message: last.contains(document.elementFromPoint(innerWidth / 2, innerHeight - 5)),
      }
    }, theme)
    assert.deepEqual(result, { scroll: 'visible', header: 0, message: true }, 'низ страницы, ' + theme)
  }
  await page.evaluate(() => {
    delete document.documentElement.dataset.islands
    scrollTo(0, document.scrollingElement.scrollHeight)
  })
  await atBottom()
  // Высота документа до фокуса: после закрытия клавиатуры она должна вернуться к этой же.
  const docBefore = await page.evaluate(() => document.scrollingElement.scrollHeight)
  await field.focus()
  for (const offset of [0, 140, 320, 440, 0]) {
    await page.evaluate(offset => {
      Object.defineProperties(visualViewport, {
        height: { configurable: true, value: 430 },
        offsetTop: { configurable: true, value: offset },
      })
      visualViewport.dispatchEvent(new Event(offset ? 'scroll' : 'resize'))
    }, offset)
    await page.locator('.composer-dock.keyboard-open').waitFor()
    await atBottom()
    const boxes = await page.evaluate(() => [
      document.querySelector('header').getBoundingClientRect().top,
      document.querySelector('.composer').getBoundingClientRect().bottom,
    ])
    assert.deepEqual(boxes, [offset, offset + 430 - 4], 'сдвиг видимой области при клавиатуре')
  }
  // Закрываем клавиатуру до отложенного пересчёта отступа.
  await page.evaluate(() => {
    Object.defineProperty(visualViewport, 'offsetTop', { configurable: true, value: 100 })
    visualViewport.dispatchEvent(new Event('scroll'))
    document.querySelector('.composer textarea').blur()
    delete visualViewport.height
    delete visualViewport.offsetTop
    visualViewport.dispatchEvent(new Event('resize'))
  })
  await page.waitForTimeout(220) // дольше таймера в Composer (140 мс)
  const docAfter = await page.evaluate(() => document.scrollingElement.scrollHeight)
  assert.ok(Math.abs(docAfter - docBefore) <= 1, `после закрытия клавиатуры лишний отступ ленты: ${docAfter} против ${docBefore}`)
  await atBottom()
}

// Настоящие примеры из инструкции маркетплейса. Применяем через API фронтенда,
// чтобы одновременно проверить обновление переменных и сброс стилей при смене темы.
async function checkMobileThemes(page) {
  const panel = page.locator('.composer')
  const expand = page.locator('.composer-expand')
  const settled = () => page.waitForFunction(() =>
    !document.documentElement.classList.contains('theme-switching') &&
    !document.querySelector('.composer').getAnimations().length)
  await settled()
  const initial = await panel.evaluate(el => getComputedStyle(el).backgroundColor)
  await page.evaluate(async () => {
    const { useStore } = await import('/src/store.ts')
    const sid = useStore.getState().current
    useStore.setState({ jobs: [{ id: 'check', engine: 'claude', name: 'Проверка', runs: [{ sid, at: 1 }] }] })
  })
  await page.locator('.chat-job-tabs').waitFor()
  for (const density of ['compact', 'comfortable', 'default']) {
    await page.evaluate(async density => {
      const { installPackage } = await import('/src/lib/marketplace.ts')
      const { setThemeId, themePreference } = await import('/src/lib/theme.ts')
      const example = density === 'default' ? await import('/src/lib/marketplace-examples/theme.json')
        : await import('/src/lib/marketplace-examples/theme-v2.json')
      const manifest = structuredClone(example.default)
      if (manifest.style) manifest.style.density = density
      const repo = 'sample/' + density
      installPackage({ repo, manifest, revision: 'a'.repeat(40), commit: 'a'.repeat(40), assets: { fonts: [], icons: {} } })
      setThemeId(themePreference(repo))
    }, density)
    await settled()
    for (const expanded of [true, false]) {
      if (await expand.getAttribute('aria-expanded') !== String(expanded)) await expand.tap()
      await settled()
      const info = await panel.evaluate(el => {
        const style = getComputedStyle(el)
        const header = document.querySelector('main header').getBoundingClientRect()
        const tabs = document.querySelector('.chat-job-tabs').getBoundingClientRect()
        const expected = document.createElement('span')
        expected.style.background = 'color-mix(in srgb, var(--color-surface) ' +
          (el.hasAttribute('data-expanded') ? '78%' : '46%') + ', transparent)'
        el.append(expected)
        const tint = getComputedStyle(expected).backgroundColor
        expected.remove()
        return { radius: style.borderRadius, shadow: style.boxShadow, tint, bg: style.backgroundColor,
          gap: tabs.top - header.bottom, overflow: document.documentElement.scrollWidth - innerWidth }
      })
      assert.equal(info.bg, info.tint, density + ': оттенок из палитры')
      assert.ok(Math.abs(info.gap) < 1, density + ': вкладки вплотную к шапке')
      assert.equal(info.overflow, 0)
      if (density !== 'default') {
        assert.equal(info.radius, '0px')
        assert.equal(info.shadow, 'none')
      }
      const { buttons, overflow } = await measure(page)
      assert.deepEqual(overflow, [])
      for (const b of buttons.filter(b => b.height)) {
        assert.ok(b.width >= 44 && (b.disabled ? b.height >= 44 : b.touch), density + ': область касания ' + b.name)
      }
    }
  }
  await page.evaluate(async () => {
    const { setThemeId } = await import('/src/lib/theme.ts')
    setThemeId('omnex')
  })
  await settled()
  await expand.tap()
  await settled()
  assert.equal(await panel.evaluate(el => getComputedStyle(el).backgroundColor), initial)
}

// Голосовой ввод: микрофон и сеть не нужны, SpeechRecognition подменён заглушкой.
async function checkVoice(page, mobile, width) {
  const composer = page.locator('.composer')
  const field = composer.locator('textarea')
  const mic = composer.locator('.composer-send button[aria-pressed]')
  const listening = () => page.waitForFunction(() => document.querySelector('.composer button[aria-pressed="true"]'))
  const stopped = () => page.waitForFunction(() => !document.querySelector('.composer button[aria-pressed="true"]'))
  const value = (text) => page.waitForFunction((text) => document.querySelector('.composer textarea')?.value === text, text)
  const current = () => page.evaluate(() => {
    const r = window.__voice.current
    return { started: r.started, stopped: r.stopped, aborted: r.aborted }
  })
  const press = () => (mobile ? mic.tap() : mic.click())
  const sendButton = composer.getByRole('button', { name: 'Отправить', exact: true })

  await mic.waitFor()
  assert.equal(await mic.getAttribute('aria-pressed'), 'false')
  assert.equal(await mic.getAttribute('title'), 'Голосовой ввод')
  assert.equal(await mic.getAttribute('aria-label'), 'Голосовой ввод')
  // Микрофон стоит вплотную слева от кнопки отправки (или остановки).
  const micBox = await mic.boundingBox()
  const actionBox = await sendButton.boundingBox()
  assert.ok(micBox.x + micBox.width <= actionBox.x + 1, 'микрофон слева от кнопки отправки')
  assert.equal(await mic.evaluate((el) => el.nextElementSibling === document.querySelector('.composer-send > :last-child')), true, 'микрофон перед кнопкой отправки')

  // Запуск: черновик остаётся, распознанное дописывается по мере речи.
  await field.fill('Черновик')
  await field.blur()
  await press()
  await listening()
  assert.equal(await mic.getAttribute('aria-label'), 'Остановить диктовку')
  assert.equal(await mic.getAttribute('title'), 'Остановить диктовку')
  assert.equal((await current()).started, true)
  await page.evaluate(() => window.__say('привет'))
  await value('Черновик привет')
  await page.evaluate(() => window.__say('привет', ' мир'))
  await value('Черновик привет мир')
  if (mobile) {
    // При скрытой клавиатуре тап по микрофону не фокусирует поле и не поднимает клавиатуру.
    assert.notEqual(await page.evaluate(() => document.activeElement?.tagName), 'TEXTAREA', 'микрофон не фокусирует поле')
    assert.ok(!(await page.evaluate(() => document.querySelector('.composer-dock')?.classList.contains('keyboard-open'))), 'клавиатура осталась скрытой')
  } else {
    assert.equal(await page.evaluate(() => document.activeElement?.tagName), 'TEXTAREA', 'на ПК микрофон возвращает фокус полю')
  }
  // Повторное нажатие останавливает диктовку и не отправляет черновик.
  await press()
  await stopped()
  assert.equal((await current()).stopped, true)
  await value('Черновик привет мир')

  // Ручная правка прерывает диктовку, чтобы она не затёрла набранное.
  await field.fill('Текст')
  await field.blur()
  await press()
  await listening()
  await field.fill('Правка')
  await stopped()
  assert.equal((await current()).aborted, true)
  await value('Правка')

  // Отправка тоже прерывает диктовку и не запускает распознавание заново.
  await field.fill('Отправка')
  await field.blur()
  await press()
  await listening()
  const before = await page.evaluate(() => window.__voice.instances.length)
  if (mobile) await sendButton.tap()
  else await sendButton.click()
  await page.getByText('Нет связи с ПК', { exact: false }).waitFor({ timeout: 1500 })
  await stopped()
  assert.equal((await current()).aborted, true)
  assert.equal(await page.evaluate(() => window.__voice.instances.length), before)
  await page.evaluate(async () => { const { closeToast } = await import('/src/store.ts'); closeToast() })
  await field.fill('')

  if (mobile) {
    // С открытой клавиатурой тап по микрофону сохраняет фокус в поле и саму клавиатуру.
    await field.focus()
    await page.setViewportSize({ width, height: 505 })
    await page.waitForFunction(() => document.querySelector('.composer-dock')?.classList.contains('keyboard-open'))
    await press()
    await listening()
    assert.equal(await page.evaluate(() => document.activeElement?.tagName), 'TEXTAREA', 'микрофон не забирает фокус у поля')
    assert.ok(await page.evaluate(() => document.querySelector('.composer-dock')?.classList.contains('keyboard-open')), 'клавиатура осталась открытой')
    await press()
    await stopped()
    assert.equal(await page.evaluate(() => document.activeElement?.tagName), 'TEXTAREA', 'после остановки фокус остался в поле')
    assert.ok(await page.evaluate(() => document.querySelector('.composer-dock')?.classList.contains('keyboard-open')), 'после остановки клавиатура осталась открытой')
    await page.setViewportSize({ width, height: 844 })
    await field.blur()
  }
  await field.fill('')
  await stopped()
}

const browser = await chromium.launch({ channel: process.env.TEST_CHANNEL ?? 'msedge' })
try {
  for (const width of [360, 390, 1280]) {
    const mobile = width < 768
    const context = await browser.newContext({ viewport: { width, height: 844 }, isMobile: mobile, hasTouch: mobile })
    const page = await context.newPage()
    page.setDefaultTimeout(10_000)
    const errors = []
    page.on('pageerror', (error) => errors.push(error.message))
    await page.route('https://telegram.org/**', route => route.abort())
    // Web Speech API подменяем управляемой заглушкой: проверяем кнопку, дописывание
    // распознанного текста и отмену диктовки без микрофона и сети.
    await page.addInitScript(() => {
      class FakeRecognition {
        constructor() {
          this.lang = ''
          this.continuous = false
          this.interimResults = false
          this.started = false
          this.stopped = false
          this.aborted = false
          window.__voice.instances.push(this)
          window.__voice.current = this
        }
        start() { this.started = true }
        stop() { this.stopped = true; this.onend?.() }
        abort() { this.aborted = true; this.onend?.() }
      }
      window.__voice = { instances: [], current: null }
      window.SpeechRecognition = FakeRecognition
      window.webkitSpeechRecognition = FakeRecognition
      window.__say = (...phrases) => {
        const rec = window.__voice.current
        if (!rec?.started || rec.stopped || rec.aborted) throw new Error('Диктовка не запущена')
        rec.onresult?.({ results: phrases.map((transcript) => [{ transcript }]) })
      }
    })
    await page.route('**/api/**', async (route) => {
      if (route.request().url().endsWith('/api/ui-prefs')) return route.fulfill({ json: {} })
      const { pathname } = new URL(route.request().url())
      if (pathname === '/api/auth/me') return route.fulfill({ json: { authenticated: false, totp: false } })
      if (pathname === '/api/limits/claude/resets') return route.fulfill({ json: { resets } })
      if (pathname === '/api/limits/codex') return route.fulfill({ json: { limits } })
      if (pathname === '/api/delegation/team') return route.fulfill({ json: { workers: [{}, {}] } })
      return route.fulfill({ status: 404, json: { detail: 'Not found' } })
    })
    // 360 px — обычная мобильная раскладка, 390 px — путь iOS WebKit.
    if (width === 390) await page.addInitScript(() => {
      const supports = CSS.supports.bind(CSS)
      CSS.supports = (...args) => args[0] === '-webkit-touch-callout' || supports(...args)
    })
    await page.goto(base)
    await page.getByRole('button', { name: 'Войти', exact: true }).waitFor()
    const show = (next) => page.evaluate(async ({ next, accounts, meta, limits }) => {
      const { useStore } = await import('/src/store.ts')
      const { useAddons } = await import('/src/lib/addons.ts')
      useAddons.setState({ loaded: true, list: [{ repo: 'Sample/Linear', manifest: { name: 'Linear', actions: [{ label: 'Отчёт', text: 'Отчёт' }] }, settings: {} }] })
      useStore.setState({ auth: 'in', conn: 'online', meta, accounts, defaultAccount: { claude: 'c1', codex: 'x1' },
        current: next.sid, views: { [next.sid]: next }, limits: { c1: limits } })
    }, { next, accounts, meta, limits })

    const composer = page.locator('.composer')
    const mode = composer.locator('button[title*="Shift+Tab"]')
    const agent = composer.getByRole('button', { name: 'Агент для следующего сообщения' })
    const model = composer.locator('button:has(> [title^="Размышление"])')
    const send = composer.getByRole('button', { name: /^(Отправить|Поставить в очередь)/ })
    await show(view())
    if (mobile) {
      const box = await composer.boundingBox()
      assert.ok(box.x >= 8 && box.height <= 56, 'Свернутое поле занимает одну строку')
      // Лимиты — в самом окне ввода, слева от кнопки отправки, в том числе в свёрнутом виде.
      const limits = composer.locator('button[title^="Лимиты"]')
      await limits.waitFor()
      const limitsBox = await limits.boundingBox()
      const sendBox0 = await send.boundingBox()
      assert.ok(limitsBox && sendBox0 && limitsBox.x + limitsBox.width <= sendBox0.x, 'лимиты слева от кнопки отправки')
      assert.ok(limitsBox.y >= box.y && limitsBox.y + limitsBox.height <= box.y + box.height && limitsBox.x >= box.x, 'лимиты внутри окна ввода')
      // Кнопки действия: равные отступы сверху, справа и снизу (padding 3px + рамка 1px = 4px).
      const checkActionPadding = async (button, name) => {
        const c = await composer.boundingBox()
        const r = await button.boundingBox()
        assert.ok(r && Math.round(r.width) === 44 && Math.round(r.height) === 44, 'кнопка действия 44×44')
        const gaps = { сверху: r.y - c.y, справа: c.x + c.width - (r.x + r.width), снизу: c.y + c.height - (r.y + r.height) }
        for (const [side, gap] of Object.entries(gaps)) {
          assert.ok(Math.abs(gap - 4) <= .5,
            `${width}px: «${name}» — отступ ${side} ${gap.toFixed(1)}px вместо 4px (${JSON.stringify(gaps)})`)
        }
      }
      await checkActionPadding(send, 'Отправить')
      await show(view({ state: { running: true, queued: 0, model: null, started: null } }))
      const stopButton = composer.getByRole('button', { name: /^Остановить/ })
      await stopButton.waitFor()
      await checkActionPadding(stopButton, 'Остановить')
      await show(view())
      await send.waitFor()
      // Раскрытие настроек — стрелка вверх, «плюса» нет.
      const expand = composer.getByRole('button', { name: 'Действия и настройки сообщения' })
      assert.equal(await expand.locator('svg.lucide-chevron-up').count(), 1, 'Раскрытие — стрелка вверх')
      assert.equal(await expand.locator('svg.lucide-plus').count(), 0, 'Плюса у раскрытия нет')
      assert.equal(await expand.locator('svg').evaluate((el) => getComputedStyle(el).transform), 'none', 'В свёрнутом виде стрелка не повёрнута')
      await expand.tap()
      // При раскрытии стрелка поворачивается вниз.
      await page.waitForFunction(() => {
        const svg = document.querySelector('.composer-expand svg')
        const transform = svg && getComputedStyle(svg).transform
        if (!transform || transform === 'none') return false
        const m = new DOMMatrixReadOnly(transform)
        return m.a < -0.99 && m.d < -0.99
      })
      assert.equal(await expand.getAttribute('aria-expanded'), 'true')
      // Скрепка — чип в верхней строке, слева от переключателя режима.
      const attach = composer.getByRole('button', { name: 'Прикрепить файл', exact: true })
      const attachBox = await attach.boundingBox()
      const modeBox = await mode.boundingBox()
      const fieldTop = (await composer.locator('textarea').boundingBox()).y
      assert.ok(attachBox && attachBox.height === 36, 'скрепка — чип 36px')
      assert.ok(attachBox.y + attachBox.height <= fieldTop, 'скрепка над полем ввода')
      assert.ok(attachBox.x + attachBox.width <= modeBox.x, 'скрепка слева от переключателя режима')
      assert.ok(Math.abs(attachBox.y + attachBox.height / 2 - (modeBox.y + modeBox.height / 2)) < 1, 'скрепка в одной строке с режимом')
      // Иконки скиллов, аддонов и команды — тоже над полем ввода, а не под ним.
      const team = composer.getByRole('button', { name: 'Исполнители проекта' })
      await team.waitFor()
      const teamBox = await team.boundingBox()
      assert.ok(teamBox.y + teamBox.height <= fieldTop, 'иконки над полем ввода')
      // Свёрнутое поле — плавающая полупрозрачная «пилюля» с размытием фона, как в ChatGPT.
      const look = await composer.evaluate((el) => {
        const s = getComputedStyle(el)
        return { bg: s.backgroundColor, blur: s.backdropFilter }
      })
      const alpha = Number(look.bg.match(/[,/]\s*([\d.]+)\)$/)?.[1] ?? '1')
      assert.ok(alpha > 0.2 && alpha < 0.95, `фон поля полупрозрачный: ${look.bg}`)
      assert.match(look.blur, /blur\(/, 'фон поля размывается')
      // Раскрытая панель — по-прежнему «остров»: плавает поверх ленты с размытием,
      // а лента получает отступ под всю её высоту, чтобы ответы не прятались под ней.
      const flow = await page.evaluate(() => {
        const chat = document.querySelector('.chat-scroll')
        const box = document.querySelector('.composer').getBoundingClientRect()
        return { pad: parseFloat(getComputedStyle(chat).paddingBottom), chatBottom: chat.getBoundingClientRect().bottom, composerTop: box.top, composerHeight: box.height }
      })
      assert.ok(flow.pad >= flow.composerHeight - 1, `у раскрытой панели лента без отступа под неё: ${flow.pad} < ${flow.composerHeight}`)
      assert.ok(flow.composerTop < flow.chatBottom, 'раскрытая панель плавает поверх ленты')
      await expand.tap()
      await page.waitForFunction(() => document.querySelector('.composer-expand')?.getAttribute('aria-expanded') === 'false')
      const float = await page.evaluate(() => {
        const chat = document.querySelector('.chat-scroll')
        const box = document.querySelector('.composer').getBoundingClientRect()
        return { pad: parseFloat(getComputedStyle(chat).paddingBottom), chatBottom: chat.getBoundingClientRect().bottom, composerTop: box.top }
      })
      assert.ok(float.pad >= 60, 'у свёрнутой ленты есть нижний отступ под полем')
      assert.ok(float.composerTop < float.chatBottom, 'свёрнутое поле плавает поверх ленты')
      await expand.tap()
      await page.waitForFunction(() => document.querySelector('.composer-expand')?.getAttribute('aria-expanded') === 'true')
      // Большой текст: кнопки отправки и раскрытия остаются у нижнего края поля.
      await composer.locator('textarea').fill(Array.from({ length: 12 }, (_, i) => `Строка ${i + 1}`).join('\n'))
      await page.waitForFunction(() => document.querySelector('.composer textarea').getBoundingClientRect().height > 120)
      const tall = await page.evaluate(() => {
        const c = document.querySelector('.composer').getBoundingClientRect()
        const sb = document.querySelector('.composer-send button[aria-label^="Отправить"]')?.getBoundingClientRect()
        const ex = document.querySelector('.composer-expand')?.getBoundingClientRect()
        return { bottom: c.bottom, send: sb?.bottom, expand: ex?.bottom }
      })
      assert.ok(tall.send && tall.bottom - tall.send <= 5, `отправка не у нижнего края: ${tall.bottom - tall.send}`)
      assert.ok(tall.expand && tall.bottom - tall.expand <= 5, `стрелка не у нижнего края: ${tall.bottom - tall.expand}`)
      await composer.locator('textarea').fill('')
      // Длинная лента: раскрытая панель плавает поверх, но последнее сообщение остаётся над ней.
      await show(view({ items: Array.from({ length: 30 }, (_, i) => ({ id: `m${i}`, kind: 'user', text: `Сообщение ${i}`, images: 0 })) }))
      await page.waitForFunction(() => document.querySelector('.composer')?.hasAttribute('data-expanded'))
      await page.waitForFunction(() => {
        const items = [...document.querySelectorAll('.chat-scroll .space-y-4 > div')]
        const last = items[items.length - 1]?.getBoundingClientRect()
        const box = document.querySelector('.composer').getBoundingClientRect()
        return last && last.bottom <= box.top + 1
      })
      if (width === 390) await checkSafariFeed(page)
    }
    await composer.locator('button[title*="Доступно 2 сброса"]').waitFor()
    await composer.getByRole('button', { name: 'Исполнители проекта' }).getByText('2').waitFor()
    assert.equal(await composer.getByRole('button', { name: 'Голосовой ввод', exact: true }).count(), 1, 'Кнопка голосового ввода')

    if (!mobile) {
      // На ПК чипы под полем ввода, в нижней строке (она может переноситься), без отдельной строки сверху.
      const textBox = await page.locator('textarea').boundingBox()
      for (const chip of [mode, agent, model]) {
        assert.ok((await chip.boundingBox()).y >= textBox.y + textBox.height, 'на ПК чип не под полем ввода')
        assert.equal(await chip.locator('svg.lucide-chevron-down').count(), chip === mode ? 0 : 1)
      }
      // Переход через границу переносит чипы, но не пересоздаёт поле ввода.
      await page.locator('textarea').evaluate((el) => { el.dataset.mark = 'same' })
      await page.setViewportSize({ width: 390, height: 844 })
      await composer.getByRole('button', { name: 'Действия и настройки сообщения' }).click()
      await page.waitForFunction(() => {
        const text = document.querySelector('.composer textarea')
        const chip = document.querySelector('.composer button[title*="Shift+Tab"]')
        return text.dataset.mark === 'same' && chip.getBoundingClientRect().bottom <= text.getBoundingClientRect().top
      })
      assert.equal(await mode.count(), 1)
      assert.equal(await agent.count(), 1)
      assert.equal(await model.count(), 1)
      await page.setViewportSize({ width, height: 844 })
      await checkVoice(page, false, width)
      assert.deepEqual(errors, [])
      await context.close()
      continue
    }

    await page.evaluate(() => document.documentElement.style.setProperty('--sab', '34px'))
    const waitForGap = (gap) => page.waitForFunction((gap) => {
      const composer = document.querySelector('.composer')
      return Math.abs(innerHeight - composer.getBoundingClientRect().bottom - gap) < 1
    }, gap)
    await waitForGap(34)
    await composer.locator('textarea').focus()
    await page.setViewportSize({ width, height: 505 })
    await waitForGap(4)
    await page.setViewportSize({ width, height: 844 })
    await waitForGap(34)
    await composer.locator('textarea').blur()
    await page.evaluate(() => document.documentElement.style.removeProperty('--sab'))

    const cdp = await context.newCDPSession(page)
    // Тап по стрелке при открытой клавиатуре раскрывает панель с первого касания:
    // клавиатура сворачивается, поле сдвигается, но касание уже сработало.
    const expand = composer.getByRole('button', { name: 'Действия и настройки сообщения' })
    await expand.tap()
    assert.equal(await expand.getAttribute('aria-expanded'), 'false')
    // Следующее нажатие с клавиатуры не должно считаться дублем касания.
    await expand.press('Enter')
    assert.equal(await expand.getAttribute('aria-expanded'), 'true')
    await expand.tap()
    const field = composer.locator('textarea')
    await field.focus()
    await page.setViewportSize({ width, height: 505 })
    await page.waitForFunction(() => document.querySelector('.composer-dock')?.classList.contains('keyboard-open'))
    const arrow = await expand.boundingBox()
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x: arrow.x + arrow.width / 2, y: arrow.y + arrow.height / 2 }] })
    await page.setViewportSize({ width, height: 844 })
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
    await field.blur()
    await page.waitForFunction(() => document.querySelector('.composer-expand')?.getAttribute('aria-expanded') === 'true')
    // Обратный тап: скрытие панели при открытой клавиатуре не должно сворачивать клавиатуру.
    await field.focus()
    await page.setViewportSize({ width, height: 505 })
    await page.waitForFunction(() => document.querySelector('.composer-dock')?.classList.contains('keyboard-open'))
    const arrow2 = await expand.boundingBox()
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x: arrow2.x + arrow2.width / 2, y: arrow2.y + arrow2.height / 2 }] })
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
    await page.waitForFunction(() => document.querySelector('.composer-expand')?.getAttribute('aria-expanded') === 'false')
    assert.equal(await page.evaluate(() => document.activeElement?.tagName), 'TEXTAREA', 'после скрытия панели поле осталось в фокусе')
    assert.ok(await page.evaluate(() => document.querySelector('.composer-dock')?.classList.contains('keyboard-open')), 'клавиатура осталась открытой')
    // Повторно раскрываем, пока клавиатура открыта. Тап не меняет ни фокус, ни выделение.
    await field.fill('Черновик')
    await field.evaluate(input => input.setSelectionRange(2, 5))
    for (const expanded of ['true', 'false']) {
      await expand.tap()
      assert.equal(await expand.getAttribute('aria-expanded'), expanded)
      assert.deepEqual(await field.evaluate(input => [
        document.activeElement === input, input.selectionStart, input.selectionEnd,
        !!input.closest('.keyboard-open'),
      ]), [true, 2, 5, true])
    }
    await field.fill('')
    await page.setViewportSize({ width, height: 844 })
    await field.blur()
    await expand.tap()
    await page.waitForFunction(() => document.querySelector('.composer-expand')?.getAttribute('aria-expanded') === 'true')
    // При скрытой клавиатуре стрелка не должна фокусировать поле и поднимать клавиатуру.
    assert.notEqual(await page.evaluate(() => document.activeElement?.tagName), 'TEXTAREA', 'тап по стрелке не фокусирует поле')
    assert.ok(!(await page.evaluate(() => document.querySelector('.composer-dock')?.classList.contains('keyboard-open'))), 'клавиатура осталась скрытой')
    await expand.tap()
    await page.waitForFunction(() => document.querySelector('.composer-expand')?.getAttribute('aria-expanded') === 'false')
    assert.notEqual(await page.evaluate(() => document.activeElement?.tagName), 'TEXTAREA', 'скрытие панели не фокусирует поле')
    assert.ok(!(await page.evaluate(() => document.querySelector('.composer-dock')?.classList.contains('keyboard-open'))), 'скрытие панели не поднимает клавиатуру')
    await expand.tap()
    await page.waitForFunction(() => document.querySelector('.composer-expand')?.getAttribute('aria-expanded') === 'true')
    // Отправка при открытой клавиатуре срабатывает с первого касания, даже если
    // клавиатура успела свернуться и сдвинуть поле до click.
    await expand.tap()
    await page.waitForFunction(() => document.querySelector('.composer-expand')?.getAttribute('aria-expanded') === 'false')
    await field.fill('Проверка отправки')
    await field.focus()
    await page.setViewportSize({ width, height: 505 })
    await page.waitForFunction(() => document.querySelector('.composer-dock')?.classList.contains('keyboard-open'))
    const sendButton = composer.getByRole('button', { name: 'Отправить', exact: true })
    const sendBox = await sendButton.boundingBox()
    // Движение пальца и отменённый жест не должны отправить черновик.
    const rail = page.getByRole('navigation', { name: 'Инструменты' })
    await swipe(sendBox.x + 20, sendBox.y + 20, -150, 2)
    await rail.waitFor()
    await swipe(width - 160, 320, 140, 0)
    await rail.waitFor({ state: 'hidden' })
    await swipe(sendBox.x + 20, sendBox.y + 20, 1, -60)
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x: sendBox.x + 20, y: sendBox.y + 20 }] })
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchCancel', touchPoints: [] })
    assert.equal(await page.getByText('Нет связи с ПК', { exact: false }).count(), 0)
    assert.equal(await field.inputValue(), 'Проверка отправки')
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x: sendBox.x + sendBox.width / 2, y: sendBox.y + sendBox.height / 2 }] })
    await page.setViewportSize({ width, height: 844 })
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
    await page.getByText('Нет связи с ПК', { exact: false }).waitFor({ timeout: 1500 })
    assert.equal(await page.evaluate(() => document.activeElement?.tagName), 'TEXTAREA', 'после отправки поле осталось в фокусе')
    await page.evaluate(async () => { const { closeToast } = await import('/src/store.ts'); closeToast() })
    await field.fill('')
    await expand.tap()
    await page.waitForFunction(() => document.querySelector('.composer-expand')?.getAttribute('aria-expanded') === 'true')
    // Скрепка при открытой клавиатуре не должна забирать фокус у поля и сворачивать клавиатуру.
    await field.focus()
    await page.setViewportSize({ width, height: 505 })
    await page.waitForFunction(() => document.querySelector('.composer-dock')?.classList.contains('keyboard-open'))
    const attach = composer.getByRole('button', { name: 'Прикрепить файл', exact: true })
    const attachTapBox = await attach.boundingBox()
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x: attachTapBox.x + attachTapBox.width / 2, y: attachTapBox.y + attachTapBox.height / 2 }] })
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
    await page.locator('.sheet-body').waitFor()
    assert.equal(await page.evaluate(() => document.activeElement?.tagName), 'TEXTAREA', 'скрепка не забирает фокус у поля')
    assert.ok(await page.evaluate(() => document.querySelector('.composer-dock')?.classList.contains('keyboard-open')), 'клавиатура осталась открытой')
    await page.keyboard.press('Escape')
    await page.locator('.sheet-body').waitFor({ state: 'detached' })
    await page.setViewportSize({ width, height: 844 })
    await field.blur()
    async function swipe(x, y, dx, dy) {
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y }] })
      for (let i = 1; i <= 6; i++) {
        await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x: x + dx * i / 6, y: y + dy * i / 6 }] })
      }
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
    }
    const backdrop = page.locator('.drawer-backdrop')
    for (const [dx, dy] of [[15, 0], [1, -90]]) {
      await swipe(8, 320, dx, dy)
      assert.equal(await backdrop.count(), 0)
    }
    const message = 'Проверяем горизонтальный свайп прямо по строке ответа в центре экрана.'
    await show(view({ items: [{ id: 'reply', kind: 'text', text: message }] }))
    const textLine = await page.locator('.chat-scroll').getByText(message, { exact: true }).evaluate(el => {
      const range = document.createRange()
      range.selectNodeContents(el)
      const x = window.innerWidth / 2
      const line = [...range.getClientRects()].find(rect => rect.left < x && rect.right > x)
      if (!line) throw new Error('Текст должен пересекать середину экрана')
      return { x, y: line.top + line.height / 2 }
    })
    await swipe(textLine.x, textLine.y, 110, 2)
    await backdrop.waitFor()
    await backdrop.tap({ position: { x: width - 8, y: 320 } })
    await backdrop.waitFor({ state: 'detached' })

    const leftBoundary = Math.floor(width * 0.6)
    await swipe(leftBoundary + 1, 320, 110, 2)
    assert.equal(await backdrop.count(), 0)
    for (const closeX of [200, width - 15]) {
      await swipe(leftBoundary, 320, 110, 2)
      await backdrop.waitFor()
      await page.waitForFunction(() => Math.abs(document.querySelector('.app-sidebar').getBoundingClientRect().left) < 1)
      await swipe(closeX, 320, -150, 2)
      await backdrop.waitFor({ state: 'detached' })
    }
    assert.equal(await rail.isVisible(), false)
    await swipe(width - 54, 320, -150, 2)
    await rail.waitFor()
    await swipe(width - 160, 320, 140, 0)
    await rail.waitFor({ state: 'hidden' })
    await swipe(width - 54, 320, -150, 2)
    await rail.waitFor()
    // В открытом меню точка «Проводника» ровно по центру строки по вертикали и справа от подписи.
    const dotInfo = await rail.locator('[data-tool="files"]').evaluate((el) => {
      const b = el.getBoundingClientRect()
      const d = el.querySelector('.workspace-tool-dot').getBoundingClientRect()
      const l = el.querySelector('.workspace-tool-label').getBoundingClientRect()
      return { center: d.top + d.height / 2 - (b.top + b.height / 2), gap: d.left - (l.left + l.width) }
    })
    assert.ok(Math.abs(dotInfo.center) <= .5, `${width}px: точка не по центру строки (${dotInfo.center.toFixed(2)}px)`)
    assert.ok(dotInfo.gap > 0, `${width}px: точка не справа от подписи`)
    await rail.locator('[data-tool="files"]').tap()
    await rail.waitFor({ state: 'hidden' })
    const panel = page.locator('.app-files-panel')
    assert.equal(Math.round((await panel.boundingBox()).width), width)
    await panel.getByRole('button', { name: 'Закрыть проводник' }).click()
    await mode.tap()
    await page.locator('.sheet-body').waitFor()
    await swipe(54, 320, 160, 2)
    assert.equal(await backdrop.count(), 0)
    await page.keyboard.press('Escape')

    const states = {
      'чат': view(),
      'новый чат': view({ items: [], folder: 'D:/Projects/очень-длинное-название-папки-проекта-для-проверки' }),
      'оркестратор': view({ prefs: { model: 'opus', mode: 'bypassPermissions', effort: 'high', orchestrator: { on: true, model: 'sonnet', effort: 'medium' } } }),
      'Codex': view({ engine: 'codex', prefs: { model: null, mode: 'bypassPermissions', effort: 'max' } }),
      'API': view({ engine: 'api', prefs: { model: null, mode: 'bypassPermissions', effort: null } }),
      'очередь': view({ state: { running: true, queued: 3, model: null, started: null } }),
    }
    for (const [label, state] of Object.entries(states)) {
      await show(state)
      await composer.locator(`textarea[placeholder*="${label === 'API' ? 'OpenRouter' : label === 'Codex' ? 'Codex' : 'Claude'}"]`).waitFor()
      const where = `${width}px, ${label}`
      const { buttons, overflow } = await measure(page)
      assert.deepEqual(overflow, [], `${where}: горизонтальное переполнение`)
      for (const b of buttons) {
        assert.ok(b.inside, `${where}: «${b.name}» вылезает за панель`)
        // Выключенная кнопка отправки попаданий не принимает — у неё проверяется только размер.
        assert.ok(b.disabled ? b.height >= 44 : b.touch, `${where}: «${b.name}» — касание меньше 44px`)
        assert.ok(b.width >= 44, `${where}: «${b.name}» уже 44px`)
      }
      for (const [i, a] of buttons.entries()) {
        for (const b of buttons.slice(i + 1)) {
          const overlap = Math.min(a.right, b.right) - Math.max(a.left, b.left) > .5 && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > .5
          assert.ok(!overlap, `${where}: «${a.name}» и «${b.name}» пересекаются`)
        }
      }
      const textTop = (await page.locator('textarea').boundingBox()).y
      for (const chip of [mode, agent, model]) {
        const r = await chip.boundingBox()
        assert.equal(r.height, 36)
        assert.ok(r.y + r.height <= textTop, `${where}: чип не над полем`)
      }
      // У кнопки режима есть доступное имя, столбики размышления не обрезаны.
      assert.ok((await mode.getAttribute('aria-label'))?.trim().length > 0, `${where}: у режима нет подписи`)
      assert.ok((await agent.boundingBox()).width >= 72 && (await model.boundingBox()).width >= 72)
      const bars = await model.locator('svg').last().boundingBox()
      const chipBox = await model.boundingBox()
      assert.ok(bars.width >= 13 && bars.x + bars.width <= chipBox.x + chipBox.width, `${where}: столбики обрезаны`)
      if (label !== 'очередь') {
        const s = await send.boundingBox()
        assert.deepEqual([s.width, s.height], [44, 44])
      }
      if (label === 'API') {
        assert.equal(await composer.getByTitle('Скиллы, агенты, MCP, контекст').count(), 0)
        assert.equal(await composer.getByRole('button', { name: 'Исполнители проекта' }).count(), 0)
        assert.equal(await composer.locator('button[title^="Лимиты"]').count(), 0)
      }
      if (label === 'новый чат') {
        const folder = await composer.getByRole('button', { name: 'Папка или проект сессии' }).boundingBox()
        assert.equal(folder.height, 36)
        assert.ok(folder.y + folder.height <= (await mode.boundingBox()).y, 'папка не над чипами')
      }
      if (label === 'очередь') {
        const stop = composer.getByRole('button', { name: 'Остановить, в очереди: 3' })
        assert.equal((await stop.innerText()).trim(), '3')
        assert.equal(await composer.getByText('в очереди: 3').count(), 0)
        // Если действие поменялось под пальцем, отпускание не нажимает новую кнопку.
        const box = await stop.boundingBox()
        await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x: box.x + 20, y: box.y + 20 }] })
        await page.locator('textarea').fill('Ещё задача')
        await composer.getByRole('button', { name: 'Поставить в очередь, в очереди: 3' }).waitFor()
        await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
        assert.equal(await page.getByText('Нет связи с ПК', { exact: false }).count(), 0)
        await page.locator('textarea').fill('')
      }
    }

    await show(view())
    for (const [chip, expected] of [[mode, 'Разрешения'], [agent, 'Агент и аккаунт'], [model, 'Уровень размышления']]) {
      await chip.tap()
      await page.locator('.sheet-body').getByText(expected, { exact: true }).waitFor()
      await page.keyboard.press('Escape')
      await page.locator('.sheet-body').waitFor({ state: 'detached' })
    }
    // Цвет интерфейса браузера (theme-color) — видимый фон: на телефоне это фон чата даже
    // у темы с островками; при повороте в широкое окно — фон между островками, и обратно.
    const themeColor = () => page.evaluate(() => document.querySelector('meta[name="theme-color"]')?.content)
    await page.evaluate(() => {
      document.documentElement.dataset.islands = ''
      document.documentElement.style.setProperty('--color-canvas', '#123456')
    })
    assert.equal(await themeColor(), '#fafafa', 'на телефоне адресная строка цвета фона чата')
    await page.setViewportSize({ width: 900, height: 844 })
    await page.waitForFunction(() => document.querySelector('meta[name="theme-color"]')?.content === '#123456')
    await page.setViewportSize({ width, height: 844 })
    await page.waitForFunction(() => document.querySelector('meta[name="theme-color"]')?.content === '#fafafa')
    await page.evaluate(() => {
      delete document.documentElement.dataset.islands
      document.documentElement.style.removeProperty('--color-canvas')
    })
    await show(view({ items: Array.from({ length: 30 }, (_, i) => ({ id: 'r' + i, kind: 'user', text: 'Тема ' + i, images: 0 })) }))
    await checkMobileThemes(page)
    await show(view())
    await checkVoice(page, true, width)
    assert.deepEqual(errors, [])
    await context.close()
  }
} finally {
  await browser.close()
}
console.log('composer mobile: ok')
