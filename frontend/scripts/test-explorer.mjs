// Pure path/sort regressions. No browser, server, credentials or agent calls.
import assert from 'node:assert/strict'
import { breadcrumbs, parentPath, samePath, sortEntries } from '../src/lib/explorer.ts'
assert.equal(samePath('D:\\Projects\\', 'd:/projects'), true)
assert.equal(parentPath('D:\\Projects\\demo\\readme.md'), 'D:\\Projects\\demo\\')
assert.equal(parentPath('C:\\readme.md'), 'C:\\')
assert.deepEqual(breadcrumbs('D:\\Projects\\demo'), [
  { name: 'D:', path: 'D:\\' }, { name: 'Projects', path: 'D:\\Projects' }, { name: 'demo', path: 'D:\\Projects\\demo' },
])
assert.deepEqual(breadcrumbs('\\\\server\\share\\folder'), [
  { name: '//server/share', path: '\\\\server\\share\\' }, { name: 'folder', path: '\\\\server\\share\\folder' },
])
assert.deepEqual(breadcrumbs('/home/user'), [
  { name: '/', path: '/' }, { name: 'home', path: '/home' }, { name: 'user', path: '/home/user' },
])
const entries = [
  { name: 'file10.txt', dir: false, size: 10, mtime: 2 },
  { name: 'file2.txt', dir: false, size: 20, mtime: 1 },
  { name: 'folder', dir: true, size: 0, mtime: 3 },
]
assert.deepEqual(sortEntries(entries, 'name', false).map((e) => e.name), ['folder', 'file2.txt', 'file10.txt'])
assert.deepEqual(sortEntries(entries, 'size', true).map((e) => e.name), ['folder', 'file2.txt', 'file10.txt'])
assert.deepEqual(sortEntries(entries, 'mtime', true).map((e) => e.name), ['folder', 'file10.txt', 'file2.txt'])
assert.equal(entries[0].name, 'file10.txt')
console.log('Explorer: Windows/UNC/POSIX paths, parent folders, natural sorting and folder ordering passed')
