// Git client library checks against real git: partial patches must apply exactly as selected,
// graph lanes must stay consistent. Temporary repositories only, no server or browser.
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { parseDiff, partialPatch, pairLines, splitRows } from '../src/lib/git-diff.ts'
import { buildGraph, parseRefs } from '../src/lib/git-graph.ts'

const dir = mkdtempSync(join(tmpdir(), 'git-client-test-'))
const git = (...args) => execFileSync('git', ['-c', 'core.quotepath=false', ...args], { cwd: dir, encoding: 'utf8', input: args.input })
const apply = (patch, ...flags) => execFileSync('git', ['apply', '--recount', ...flags, '-'], { cwd: dir, input: patch })
const write = (name, lines) => writeFileSync(join(dir, name), lines.join('\n') + '\n')
const staged = (name) => git('show', `:${name}`)
try {
  git('init', '-q', '-b', 'main')
  git('config', 'user.name', 'T'); git('config', 'user.email', 't@e'); git('config', 'core.autocrlf', 'false')
  const base = Array.from({ length: 20 }, (_, i) => `line ${i + 1}`)
  write('код.txt', base)
  git('add', '-A'); git('commit', '-qm', 'base')

  // Изменения в двух блоках: правка строки 2, удаление 3, добавление после 4; правка строки 18
  const changed = [...base]
  changed[1] = 'LINE 2'
  changed.splice(2, 1)
  changed.splice(3, 0, 'new A', 'new B')
  changed[changed.indexOf('line 18')] = 'LINE 18'
  write('код.txt', changed)

  let file = parseDiff(git('diff', '--', 'код.txt'))[0]
  assert.equal(file.path, 'код.txt')
  assert.equal(file.hunks.length, 2)
  assert.equal(file.added, 4)
  assert.equal(file.removed, 3)
  assert.deepEqual(file.hunks[0].lines.filter((l) => l.type === 'add').map((l) => l.new), [2, 4, 5])

  // Подготовить только «new A» (без «new B» и без правки строки 2)
  const pickA = (h, i) => file.hunks[h].lines[i].text === 'new A'
  apply(partialPatch(file, pickA, false), '--cached')
  const afterA = [...base]; afterA.splice(4, 0, 'new A')
  assert.equal(staged('код.txt'), afterA.join('\n') + '\n', 'only the selected added line is staged')

  // Подготовить удаление строки 3 — без соседних изменений
  file = parseDiff(git('diff', '--', 'код.txt'))[0]
  apply(partialPatch(file, (h, i) => file.hunks[h].lines[i].type === 'del' && file.hunks[h].lines[i].text === 'line 3', false), '--cached')
  const afterDel = afterA.filter((l) => l !== 'line 3')
  assert.equal(staged('код.txt'), afterDel.join('\n') + '\n', 'a selected deletion is staged alone')

  // Убрать «new A» обратно из подготовленного (обратное применение к индексу)
  file = parseDiff(git('diff', '--cached', '--', 'код.txt'))[0]
  apply(partialPatch(file, (h, i) => file.hunks[h].lines[i].text === 'new A', true), '--cached', '--reverse')
  assert.equal(staged('код.txt'), base.filter((l) => l !== 'line 3').join('\n') + '\n', 'unstaging one line keeps the rest staged')

  // Отменить в рабочей копии только второй блок (строка 18)
  file = parseDiff(git('diff', '--', 'код.txt'))[0]
  const second = file.hunks.length - 1
  apply(partialPatch(file, (h) => h === second, true), '--reverse')
  const work = readFileSync(join(dir, 'код.txt'), 'utf8')
  assert.ok(work.includes('line 18\n') && !work.includes('LINE 18'), 'discarded hunk is reverted in the work tree')
  assert.ok(work.includes('LINE 2') && work.includes('new B'), 'other work tree changes survive')

  // Новый файл, подготовленный целиком, частично убираем из индекса
  write('новый.txt', ['a', 'b', 'c'])
  git('add', 'новый.txt')
  file = parseDiff(git('diff', '--cached', '--', 'новый.txt'))[0]
  assert.ok(file.isNew)
  apply(partialPatch(file, (h, i) => file.hunks[h].lines[i].text === 'b', true), '--cached', '--reverse')
  assert.equal(staged('новый.txt'), 'a\nc\n', 'part of a new file can be unstaged')

  // Файл без перевода строки в конце
  writeFileSync(join(dir, 'eol.txt'), 'x\ny')
  git('add', 'eol.txt'); git('commit', '-qm', 'eol')
  writeFileSync(join(dir, 'eol.txt'), 'x\ny\nz')
  file = parseDiff(git('diff', '--', 'eol.txt'))[0]
  assert.ok(file.hunks[0].lines.some((l) => l.noEol))
  apply(partialPatch(file, () => true, false), '--cached')
  assert.equal(staged('eol.txt'), 'x\ny\nz', 'no-newline markers survive patch rebuilding')

  // Пары строк и колонки
  const pairs = pairLines([{ type: 'ctx' }, { type: 'del' }, { type: 'del' }, { type: 'add' }, { type: 'add' }, { type: 'add' }, { type: 'del' }, { type: 'add' }])
  assert.deepEqual([...pairs.entries()].sort((a, b) => a[0] - b[0]), [[6, 7], [7, 6]], 'only equal-sized blocks pair up')
  const rows = splitRows([{ type: 'ctx', text: 'c' }, { type: 'del', text: 'd' }, { type: 'add', text: 'a1' }, { type: 'add', text: 'a2' }])
  assert.deepEqual(rows.map((r) => [r.left?.line.text ?? null, r.right?.line.text ?? null]), [['c', 'c'], ['d', 'a1'], [null, 'a2']])

  // Граф: слияние ветки
  git('switch', '-qc', 'feature')
  write('f.txt', ['f']); git('add', '-A'); git('commit', '-qm', 'feature')
  git('switch', '-q', 'main')
  write('m.txt', ['m']); git('add', '-A'); git('commit', '-qm', 'main work')
  git('merge', '-q', '--no-ff', '--no-edit', 'feature')
  const log = git('log', '--date-order', '--format=%H %P', '--all').trim().split('\n').map((l) => { const [hash, ...parents] = l.split(' '); return { hash, parents } })
  const graph = buildGraph(log)
  assert.equal(graph.length, log.length)
  assert.ok(graph[0].merge, 'merge commit is marked')
  assert.equal(Math.max(...graph.map((r) => r.width)), 2, 'two lanes for one feature branch')
  assert.equal(graph[graph.length - 1].col, 0, 'root returns to the first lane')
  for (const row of graph) for (const s of row.segments) assert.ok(s.x1 >= 0 && s.x2 >= 0 && s.y1 <= s.y2)

  const badges = parseRefs(['HEAD -> main', 'origin/main', 'origin/HEAD', 'tag: v1', 'feature', 'origin/other'], ['origin'], { main: 'origin/main', feature: null })
  assert.deepEqual(badges.map((b) => [b.kind, b.name, !!b.current, !!b.synced]), [
    ['local', 'main', true, true], ['local', 'feature', false, false], ['remote', 'origin/other', false, false], ['tag', 'v1', false, false],
  ])
  console.log('Git client: partial staging patches, no-EOL, new files, graph lanes and ref badges passed')
} finally {
  rmSync(dir, { recursive: true, force: true })
}
