// Stop-хук: если исходники фронта новее собранного dist — пересобрать,
// чтобы правки сразу были видны в mini app (бэкенд раздаёт frontend/dist с no-store).
import { execSync } from 'node:child_process'
import { existsSync, mkdirSync, readdirSync, readFileSync, rmSync, statSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = join(dirname(fileURLToPath(import.meta.url)), '..', '..')
const front = join(root, 'frontend')
const stamp = join(front, 'dist', 'index.html')

let input = {}
try { input = JSON.parse(readFileSync(0, 'utf8') || '{}') } catch {}

function newest(p) {
  if (!existsSync(p)) return 0
  const s = statSync(p)
  if (!s.isDirectory()) return s.mtimeMs
  let m = 0
  for (const e of readdirSync(p)) m = Math.max(m, newest(join(p, e)))
  return m
}

const sources = ['src', 'public', 'index.html', 'vite.config.ts', 'package.json', 'tsconfig.app.json', 'tsconfig.json']
const changed = Math.max(...sources.map((s) => newest(join(front, s))))
const built = existsSync(stamp) ? statSync(stamp).mtimeMs : 0
if (changed <= built) process.exit(0)

// Несколько сессий могут закончить одновременно — собирает одна.
const lock = join(front, 'node_modules', '.build-lock')
try { mkdirSync(lock) } catch {
  if (Date.now() - statSync(lock).mtimeMs < 5 * 60_000) process.exit(0)
}
try {
  execSync('npm run build', { cwd: front, stdio: 'pipe', timeout: 5 * 60_000 })
  console.log('Фронтенд пересобран — изменения уже в mini app.')
} catch (e) {
  const out = `${e.stdout || ''}${e.stderr || ''}`.split('\n').slice(-40).join('\n')
  if (input.stop_hook_active) process.exit(0) // не зацикливаемся, если починить не удалось
  process.stderr.write(`Сборка фронтенда упала, изменения не попали в mini app. Исправь ошибки:\n${out}`)
  process.exit(2)
} finally {
  rmSync(lock, { recursive: true, force: true })
}
