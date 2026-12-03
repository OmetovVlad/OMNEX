// Скриншоты интерфейса: node scripts/screens.mjs <логин> <пароль> <папка-песочница>
import { mkdirSync } from 'node:fs'
import { chromium } from 'playwright-core'

const [user, pass, sandbox] = process.argv.slice(2)
const OUT = new URL('../../screenshots/', import.meta.url).pathname.replace(/^\/(\w:)/, '$1')
const URL_ = 'http://localhost:5173'
mkdirSync(OUT, { recursive: true })

const browser = await chromium.launch({ channel: 'msedge' })
const desk = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1.5, locale: 'ru-RU' })
const page = await desk.newPage()
page.on('pageerror', (e) => console.log('PAGE ERROR', e.message))
const shot = async (p, name) => {
  await p.waitForTimeout(400)
  await p.screenshot({ path: OUT + name + '.png' })
  console.log('saved', name)
}

// 1. вход
await page.goto(URL_)
await page.getByPlaceholder('Логин').waitFor()
await page.getByPlaceholder('Логин').fill(user)
await page.getByPlaceholder('Пароль').fill(pass)
await shot(page, '01-login')
await page.getByRole('button', { name: 'Войти' }).click()

// 2. стартовый экран
await page.getByText('С возвращением').waitFor()
await page.waitForTimeout(800)
await shot(page, '02-welcome')

// 3. выбор проекта
await page.getByRole('button', { name: 'Новая сессия' }).first().click()
await shot(page, '03-project-picker')
await page.keyboard.press('Escape')
await page.mouse.click(5, 5)

// 4. новая сессия в песочнице, запрос с правкой файла → карточка разрешения
await page.goto(URL_)
await page.getByText('С возвращением').waitFor()
await page.getByRole('button', { name: 'Новая сессия' }).first().click()
await page.getByPlaceholder('Поиск папки…').fill('sandbox')
await page.getByRole('button', { name: sandbox }).click()
await page.getByText('Чем займёмся?').waitFor({ timeout: 10000 })
await page.reload() // проверка: черновик переживает перезагрузку
await page.getByText('Чем займёмся?').waitFor({ timeout: 10000 })
await shot(page, '04-new-session')

const box = page.getByPlaceholder(/Напишите задачу/)
await box.fill('Составь план из 3 пунктов через TodoWrite, затем в файле hello.txt замени «привет» на «привет, мир» и добавь строку «вторая строка». Потом коротко расскажи, что сделал, с примером кода на Python.')
await box.press('Enter')
await page.getByText(/Разрешить|хочет/).first().waitFor({ timeout: 120000 })
await page.waitForTimeout(800)
await shot(page, '05-permission')
await page.getByRole('button', { name: 'Разрешить', exact: true }).click()
await page.getByText('✓ Готово').waitFor({ timeout: 180000 })
await page.waitForTimeout(800)
await shot(page, '06-done')

// 5. мобильная версия
const mob = await browser.newContext({
  viewport: { width: 390, height: 844 }, deviceScaleFactor: 3, isMobile: true, hasTouch: true, locale: 'ru-RU',
  storageState: await desk.storageState(),
})
const m = await mob.newPage()
await m.goto(page.url())
await m.getByText('✓ Готово').first().waitFor({ timeout: 15000 })
await shot(m, '07-mobile-chat')
await m.locator('header button').first().click()
await shot(m, '08-mobile-sidebar')

// 6. большая сессия с историей
await page.goto(URL_ + '/#/s/' + process.env.BIG_SESSION)
await page.reload()
await page.waitForTimeout(2500)
await shot(page, '09-history')

await browser.close()
