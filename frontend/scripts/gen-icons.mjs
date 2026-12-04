// Иконки, которые может заменить тема. Собирает все иконки lucide, используемые в src, в src/lib/icons.tsx
// (обёртки, подставляющие иконку темы) и переводит импорты 'lucide-react' на этот модуль.
// Запуск: node scripts/gen-icons.mjs; с --check только проверяет, что всё актуально (для тестов).
import { readdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, join, relative, sep } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = join(dirname(fileURLToPath(import.meta.url)), '..')
const src = join(root, 'src')
const target = join(src, 'lib', 'icons.tsx')
const docs = join(root, '..', 'backend', 'MARKETPLACE.md')
const check = process.argv.includes('--check')
const IMPORT = /import\s*\{([^}]*)\}\s*from\s*(['"])([^'"]+)\2/g
// Не иконки, а другие экспорты src/lib/icons.tsx.
const EXTRA = new Set(['Icon', 'THEME_ICON_IDS'])

const files = []
const walk = (dir) => {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name)
    if (entry.isDirectory()) walk(path)
    else if (/\.(tsx?|jsx?)$/.test(entry.name) && path !== target) files.push(path)
  }
}
walk(src)

// Имя экспорта lucide → id иконки (имя файла), например Loader2 → loader-circle.
const ids = new Map()
const index = readFileSync(join(root, 'node_modules', 'lucide-react', 'dist', 'esm', 'lucide-react.mjs'), 'utf8')
for (const [, names, id] of index.matchAll(/export \{([^}]*)\} from '\.\/icons\/([a-z0-9-]+)\.mjs'/g)) {
  for (const [, name] of names.matchAll(/default as (\w+)/g)) ids.set(name, id)
}

const iconsModule = (from) => {
  const path = relative(dirname(from), join(src, 'lib', 'icons')).split(sep).join('/')
  return path.startsWith('.') ? path : `./${path}`
}

const used = new Set()
const problems = []
for (const file of files) {
  const text = readFileSync(file, 'utf8')
  let changed = false
  const next = text.replace(IMPORT, (statement, names, quote, from) => {
    const isLucide = from === 'lucide-react'
    const isIcons = from === iconsModule(file)
    if (!isLucide && !isIcons) return statement
    for (const part of names.split(',').map((s) => s.trim()).filter(Boolean)) {
      if (part.startsWith('type ')) continue
      const name = part.split(/\s+as\s+/)[0]
      if (EXTRA.has(name)) continue
      if (!ids.has(name)) problems.push(`${relative(root, file)}: ${name} — не иконка lucide`)
      used.add(name)
    }
    if (!isLucide) return statement
    changed = true
    return statement.replace(`${quote}lucide-react${quote}`, `${quote}${iconsModule(file)}${quote}`)
  })
  if (changed) {
    if (check) problems.push(`${relative(root, file)}: импортирует 'lucide-react' напрямую — используйте src/lib/icons`)
    else writeFileSync(file, next)
  }
}

const names = [...used].sort()
const body = `// Сгенерировано scripts/gen-icons.mjs — не правьте вручную. Новая иконка: импортируйте её из этого модуля
// так же, как из 'lucide-react', и запустите node scripts/gen-icons.mjs.
/* eslint-disable react/only-export-components -- модуль только переэкспортирует иконки */
import { createElement, forwardRef } from 'react'
import {
  Icon, type LucideIcon, type LucideProps,
${names.map((name) => `  ${name} as ${name}Base,`).join('\n')}
} from 'lucide-react'
import { useThemeIcons } from './theme-icons'

/** Произвольная иконка по данным (предпросмотр иконок темы). */
export { Icon }
export type { LucideIcon, LucideProps }

/** Иконка lucide, которую тема может заменить своей с тем же id. */
function themed(id: string, Base: LucideIcon): LucideIcon {
  const Themed = forwardRef<SVGSVGElement, LucideProps>((props, ref) => {
    const icon = useThemeIcons((s) => s.icons[id])
    return icon ? createElement(Icon, { ...props, ref, icon }) : createElement(Base, { ...props, ref })
  })
  Themed.displayName = Base.displayName
  return Themed as LucideIcon
}

${names.map((name) => `export const ${name} = themed('${ids.get(name)}', ${name}Base)`).join('\n')}

/** id всех иконок, которые может заменить тема. */
export const THEME_ICON_IDS = ${JSON.stringify([...new Set(names.map((name) => ids.get(name)))].sort())}
`

const list = [...new Set(names.map((name) => ids.get(name)))].sort().map((id) => `\`${id}\``).join(', ')
const docsText = readFileSync(docs, 'utf8')
const docsNext = docsText.replace(/(<!-- icons:start -->)[\s\S]*?(<!-- icons:end -->)/, `$1\n${list}\n$2`)

if (check) {
  if (readFileSync(target, 'utf8').replace(/\r\n/g, '\n') !== body) problems.push('src/lib/icons.tsx устарел: запустите node scripts/gen-icons.mjs')
  if (docsNext !== docsText) problems.push('Список иконок в backend/MARKETPLACE.md устарел: запустите node scripts/gen-icons.mjs')
} else {
  writeFileSync(target, body)
  if (docsNext !== docsText) writeFileSync(docs, docsNext)
}
if (problems.length) {
  console.error(problems.join('\n'))
  process.exit(1)
}
console.log(check ? `Иконки в порядке: ${names.length}` : `Готово: ${names.length} иконок в src/lib/icons.tsx`)
