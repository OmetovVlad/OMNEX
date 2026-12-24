import assert from 'node:assert/strict'
import { mkdirSync } from 'node:fs'
import { chromium } from 'playwright-core'

// Раздел «Сценарии» на подменённом API. Запуск: при работающем Vite (dev или preview)
//   TEST_ORIGIN=http://127.0.0.1:5173 node scripts/test-scenarios.mjs
// SHOTS=<папка> — сохранить скриншоты.
const base = process.env.TEST_ORIGIN || 'http://127.0.0.1:5173'
const shots = process.env.SHOTS
if (shots) mkdirSync(shots, { recursive: true })
const now = Date.now() / 1000

const step = (id, type, title, config = {}, on = {}) => ({ id, type, title, when: '', max_visits: 5, on, config })
const scenario = {
  id: 'sc_1', name: 'SoundLink: задача из Linear', description: 'Todo / Needs rework → ветка → review-loop → ОК → test', template: 'soundlink-linear',
  enabled: true,
  project: { cwd: 'D:/Projects/soundlink-github', base_branch: 'prod', remote: 'origin', protected_branches: ['prod', 'main'], workspace: { copy_files: ['.env.development.local'], link_dirs: ['node_modules'], install: 'npm ci', env: { SKILLS_SYNC: '0' } } },
  stand: { command: 'npm run start', port: 3000, url: 'http://localhost:3000', env: { BROWSER: 'none' }, startup_timeout: 300 },
  trigger: { kind: 'linear_issues', team: 'SL', states: ['Todo', 'Needs rework'], labels: [], assignee: 'me', interval: 5, hours: null },
  limits: { max_parallel: 1, max_queue: 10 }, agent_defaults: { account: null, model: 'sonnet', effort: 'high' },
  steps: [
    step('triage', 'agent', 'Разбор задачи', { prompt: 'Разбери {{issue.identifier}}', verdicts: { accepted: '✅', question: '❓' }, extract: {} }, { question: '@ask' }),
    step('branch', 'git', 'Ветка от prod', { action: 'prepare', branch: '{{steps.triage.data.branch}}', find_existing: true }),
    step('approve', 'approval', 'Ваше ОК', { title: 'Проверьте', body: '', edit: null, diff: true }, { rework: 'triage' }),
  ],
  created: now - 86400, updated: now - 3600,
  status: { last_poll: now - 120, next_poll: now + 180, error: null, active: 2, waiting: 1 },
}
const wait = { kind: 'approval', step: 'approve', title: 'SL-123 готова — проверьте и подтвердите', text: '**Что сделано**\n\n- кнопка блокируется во время отправки\n- тесты: 12 пройдено', user: true, actions: ['approve', 'rework', 'stand_start', 'cancel'], edit: null, sid: null, until: null, since: now - 600 }
const fullRun = {
  id: 'run_1', scenario: 'sc_1', scenario_name: scenario.name, status: 'waiting', title: 'SL-123 · Кнопка сохранения',
  issue: { id: 'i1', identifier: 'SL-123', title: 'Кнопка сохранения не блокируется', url: 'https://linear.app/x/issue/SL-123', state: 'In Progress', labels: [] },
  trigger: { kind: 'linear_issues' }, created: now - 7200, started: now - 7200, ended: null, updated: now - 600, current: 'approve',
  branch: 'fix/SL-123-save-button', workspace: 'D:/x', base_sha: 'abcdef1234567890', wait,
  steps: [
    { key: 'triage#1', step: 'triage', type: 'agent', title: 'Разбор задачи', visit: 1, status: 'done', outcome: 'accepted', started: now - 7200, ended: now - 7000, sid: 'sid-1', engine: 'claude', output: 'Вердикт: ✅ берём\n\nВетка: fix/SL-123-save-button', data: { branch: 'fix/SL-123-save-button' }, tokens: 18200 },
    { key: 'branch#1', step: 'branch', type: 'git', title: 'Ветка от prod', visit: 1, status: 'done', outcome: 'ok', started: now - 7000, ended: now - 6990, sid: null, output: '', data: {}, tokens: 0 },
    { key: 'approve#1', step: 'approve', type: 'approval', title: 'Ваше ОК', visit: 1, status: 'waiting', outcome: null, started: now - 600, ended: null, sid: null, output: '', data: {}, tokens: 0 },
  ],
  events: [{ at: now - 7200, level: 'info', text: 'Прогон начат по задаче SL-123' }, { at: now - 650, level: 'warn', text: 'Ревью: 2 круга' }],
  stand: null, usage: { tokens: 18200 }, attention: true, input: null,
}
const summary = (r) => ({ ...r, events: undefined, steps: r.steps.map(({ step, title, status, outcome }) => ({ step, title, status, outcome })) })
const runs = [
  summary(fullRun),
  { ...summary(fullRun), id: 'run_2', status: 'running', wait: null, attention: false, title: 'SL-124 · Профиль', issue: { ...fullRun.issue, identifier: 'SL-124', title: 'Профиль: аватар' } },
  { ...summary(fullRun), id: 'run_3', status: 'done', wait: null, attention: false, ended: now - 100, title: 'SL-100 · Готово', issue: { ...fullRun.issue, identifier: 'SL-100', title: 'Старая задача' } },
]
const diff = { base: 'abcdef12', head: '12345678', files: [{ path: 'src/a.tsx', added: 2, removed: 1 }], patch: 'diff --git a/src/a.tsx b/src/a.tsx\nindex 1..2 100644\n--- a/src/a.tsx\n+++ b/src/a.tsx\n@@ -1,3 +1,4 @@\n const a = 1\n-const b = 2\n+const b = 3\n+const c = 4\n', truncated: false }

const browser = await chromium.launch({ channel: process.env.TEST_CHANNEL || 'msedge' })
try {
  for (const mobile of [false, true]) {
    const context = await browser.newContext({ viewport: mobile ? { width: 390, height: 844 } : { width: 1440, height: 1000 }, isMobile: mobile, hasTouch: mobile })
    const page = await context.newPage()
    page.setDefaultTimeout(10_000)
    const errors = []
    const calls = []
    page.on('pageerror', (error) => errors.push(error.message))
    await page.route('**/api/**', async (route) => {
      const req = route.request()
      const url = new URL(req.url())
      const p = url.pathname
      if (p === '/api/auth/me') return route.fulfill({ json: { authenticated: true, totp: false } })
      if (p === '/api/meta') return route.fulfill({ json: { models: [{ value: 'sonnet', displayName: 'Sonnet' }, { value: 'opus', displayName: 'Opus' }], efforts: [], modes: [], default_model: null, default_mode: 'default', roots: [] } })
      if (p === '/api/projects') return route.fulfill({ json: [{ id: 'p1', name: 'soundlink-github', folders: [{ path: 'D:/Projects/soundlink-github', primary: true }], hidden: false, hiddenAt: null, createdAt: 1, updatedAt: 1 }] })
      if (p === '/api/projects/known-folders') return route.fulfill({ json: [{ path: 'D:/Projects/soundlink-github', name: 'soundlink-github', root: false }] })
      if (p === '/api/sessions') return route.fulfill({ json: [] })
      if (p === '/api/jobs') return route.fulfill({ json: { engine: url.searchParams.get('engine'), tasks: [] } })
      if (p === '/api/scenarios' && req.method() === 'GET') return route.fulfill({ json: { scenarios: [scenario], templates: [{ id: 'soundlink-linear', name: 'SoundLink', description: 'Задача из Linear до test' }], runs, waiting: 1 } })
      if (p === '/api/scenarios/runs/run_1') return route.fulfill({ json: fullRun })
      if (p === '/api/scenarios/runs/run_1/diff') return route.fulfill({ json: diff })
      if (p === '/api/scenarios/runs/run_1/action') {
        calls.push(['action', req.postDataJSON()])
        return route.fulfill({ json: { ...fullRun, status: 'running', wait: null } })
      }
      if (p === '/api/scenarios/sc_1' && req.method() === 'PUT') {
        const body = req.postDataJSON()
        calls.push(['put', body])
        return route.fulfill({ json: { ...body, updated: now } })
      }
      if (p === '/api/scenarios/linear') return route.fulfill({ json: { ok: true, viewer: { name: 'Влад' }, teams: [{ key: 'SL', name: 'SoundLink' }] } })
      if (p === '/api/scenarios/linear/team') return route.fulfill({ json: { states: [{ name: 'Todo', type: 'unstarted' }, { name: 'Needs rework', type: 'started' }, { name: 'Test', type: 'started' }], labels: ['Bug'] } })
      if (p === '/api/addons') return route.fulfill({ json: [] })
      return route.fulfill({ status: 404, json: { detail: 'not mocked' } })
    })
    await page.routeWebSocket(/\/api\/ws/, () => {})

    await page.goto(`${base}/#/scenarios`)
    await page.getByText('SoundLink: задача из Linear').first().waitFor()
    await page.getByRole('tab', { name: /Ждут вас/ }).waitFor()
    assert.ok(await page.getByText('следующая проверка').isVisible(), 'время следующего опроса на карточке')
    if (shots) await page.screenshot({ path: `${shots}/list-${mobile ? 'mobile' : 'desktop'}.png`, fullPage: true })

    // Экран прогона: «ОК» и доработка с комментарием
    await page.getByText('Кнопка сохранения не блокируется').first().click()
    await page.getByText('SL-123 готова — проверьте и подтвердите').waitFor()
    if (shots) await page.screenshot({ path: `${shots}/run-${mobile ? 'mobile' : 'desktop'}.png`, fullPage: true })
    await page.getByRole('button', { name: 'Доработать' }).click()
    await page.getByPlaceholder(/Что доработать/).fill('Поправь отступы')
    await page.getByRole('button', { name: 'Вернуть на доработку' }).click()
    await page.waitForFunction(() => true)
    assert.deepEqual(calls.at(-1), ['action', { action: 'rework', text: 'Поправь отступы' }])

    await page.getByRole('tab', { name: 'Изменения' }).click()
    await page.getByText('src/a.tsx').first().waitFor()
    await page.getByRole('tab', { name: /Журнал/ }).click()
    await page.getByText('Прогон начат по задаче SL-123').waitFor()

    // Редактор: правка названия, переход и сохранение
    await page.goto(`${base}/#/scenarios/edit/sc_1`)
    await page.getByText('Проект и Git').waitFor()
    const name = page.locator('input').first()
    await name.fill('SoundLink v2')
    await page.getByText('Ветка от prod').click()
    if (shots) await page.screenshot({ path: `${shots}/editor-${mobile ? 'mobile' : 'desktop'}.png`, fullPage: true })
    await page.getByRole('button', { name: 'Сохранить' }).first().click()
    await page.waitForTimeout(200)
    const put = calls.findLast((c) => c[0] === 'put')
    assert.ok(put, 'PUT отправлен')
    assert.equal(put[1].name, 'SoundLink v2')
    await page.getByRole('button', { name: /JSON/ }).click()
    await page.locator('textarea').first().waitFor()

    assert.deepEqual(errors, [])
    await context.close()
  }
  console.log('scenarios: ok')
} finally {
  await browser.close()
}
