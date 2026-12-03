// Pure branch-tree regressions for the git panel. No browser, server or git calls.
import assert from 'node:assert/strict'
import { branchTree, treeFolders } from '../src/lib/git.ts'

const names = ['main', 'feature/login', 'develop', 'feature/auth/oauth', 'feature/auth/saml', 'fix/crash', 'release/2024/q1/hotfix']
const tree = branchTree(names, (n) => n)
const shape = (nodes) => nodes.map((n) => n.kind === 'leaf' ? n.name : { [n.name]: [n.count, n.path, shape(n.children)] })

assert.deepEqual(shape(tree), [
  'main', 'develop',
  { feature: [3, 'feature/', ['login', { auth: [2, 'feature/auth/', ['oauth', 'saml']] }]] },
  { fix: [1, 'fix/', ['crash']] },
  // a chain of folders without own branches collapses into one row
  { 'release/2024/q1': [1, 'release/2024/q1/', ['hotfix']] },
])
assert.deepEqual(treeFolders(tree), ['feature/', 'feature/auth/', 'fix/', 'release/2024/q1/'])
const leaf = tree[2].children[0]
assert.equal(leaf.item, 'feature/login', 'leaves keep the full branch for checkout')
assert.deepEqual(shape(branchTree(['b', 'a', 'z/x', 'A/y'], (n) => n)), ['b', 'a', { A: [1, 'A/', ['y']] }, { z: [1, 'z/', ['x']] }])
assert.deepEqual(branchTree([], (n) => n), [])
console.log('Git branch tree: folders, nesting, compact chains and ordering passed')
