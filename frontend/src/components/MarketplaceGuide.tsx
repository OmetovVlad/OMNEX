import { Copy, Package, Palette } from 'lucide-react'
import { useState } from 'react'
import addonExample from '../lib/marketplace-examples/addon.json?raw'
import themeExample from '../lib/marketplace-examples/theme.json?raw'
import type { PackageKind } from '../lib/marketplace'
import { toast } from '../store'

const OPTIONS = [
  { kind: 'theme', title: 'Тема', icon: Palette },
  { kind: 'addon', title: 'Плагин (аддон)', icon: Package },
] as const

export function MarketplaceGuide({ initialKind }: { initialKind: PackageKind }) {
  const [kind, setKind] = useState(initialKind)
  const isTheme = kind === 'theme'
  const example = isTheme ? themeExample : addonExample
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(example)
      toast('Пример omnex.json скопирован')
    } catch { toast('Выделите и скопируйте пример вручную') }
  }

  return <section className="space-y-4 pb-1 text-sm">
    <div>
      <h3 className="text-base font-semibold">Создайте свою тему или плагин</h3>
      <p className="mt-1 text-muted">Достаточно одного файла в публичном репозитории GitHub. Заявка на публикацию не нужна.</p>
    </div>
    <div role="group" aria-label="Что публикуем" className="flex flex-wrap gap-1">
      {OPTIONS.map(({ kind: value, title, icon: Icon }) => <button key={value} type="button" aria-pressed={kind === value}
        className={`tab-pill ${kind === value ? 'is-active' : ''}`} onClick={() => setKind(value)}><Icon size={15} />{title}</button>)}
    </div>
    <ol className="list-decimal space-y-2 pl-5 text-muted marker:font-semibold marker:text-fg">
      <li><strong className="text-fg">Создайте публичный репозиторий, не форк.</strong> На его странице нажмите шестерёнку рядом с <strong>About</strong> и добавьте <code>omnex-{kind}</code> в <strong>Topics</strong>. Это не Git-тег. Один репозиторий — один пакет.</li>
      <li><strong className="text-fg">Создайте файл <code>omnex.json</code>.</strong> Скопируйте пример ниже, замените название и описание. Сохраните файл в корне ветки по умолчанию в UTF-8. Лимит — 24 КиБ.</li>
      <li><strong className="text-fg">Проверьте публикацию.</strong> После индексации GitHub и обновления кеша откройте «{isTheme ? 'Темы' : 'Аддоны'}» → «Подробнее». Там Omnex проверит файл и покажет предпросмотр.</li>
    </ol>
    <div className="overflow-hidden rounded-xl border border-line bg-bg">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-3 py-2">
        <h4 className="font-medium">Пример <code>omnex.json</code></h4>
        <button type="button" onClick={copy} className="inline-flex items-center gap-1.5 rounded-md border border-line px-2.5 py-1 text-xs hover:bg-surface2"><Copy size={14} /> Копировать JSON</button>
      </div>
      <pre className="overflow-x-auto p-3 font-mono text-xs leading-relaxed" tabIndex={0}><code>{example}</code></pre>
    </div>
    <div className="space-y-2 text-muted">
      <h4 className="font-medium text-fg">Что можно поменять</h4>
      <p><code>name</code> и <code>description</code> — текст карточки. <code>version</code> — версия вида <code>1.0.0</code>; повышайте её при обновлении. Оставьте <code>schema_version: 1</code> и <code>type: "{kind}"</code>.</p>
      {isTheme ? <>
        <p><code>base</code> — светлая (<code>light</code>) или тёмная (<code>dark</code>) основа. В <code>colors</code> не удаляйте поля и используйте только цвета <code>#RRGGBB</code>.</p>
        <p><code>bg</code> — фон, <code>side</code> — боковое меню, <code>surface</code> и <code>surface2</code> — панели, <code>line</code> — границы. <code>fg</code>, <code>muted</code> и <code>faint</code> — основной и приглушённый текст; <code>accent</code>, <code>accent-hi</code> и <code>on-accent</code> — кнопка, её цвет при наведении и текст на ней.</p>
        <p>Если палитра не проходит проверку, увеличьте контраст: минимум 4,5:1 для <code>fg</code> и <code>muted</code> на всех четырёх фонах и для <code>on-accent</code> на обоих акцентах.</p>
      </> : <>
        <p>В <code>actions</code> добавьте от одного до восьми шаблонов. <code>label</code> — подпись в меню (до 60 символов), <code>text</code> — текст для черновика (до 2000 символов).</p>
        <p>После установки в поле ввода появится меню «Шаблоны аддонов». Такие плагины добавляют только текст: они не отправляют сообщения и не запускают JavaScript или команды.</p>
        <p><strong className="text-fg">Аддоны v2</strong> (<code>schema_version: 2</code>) умеют больше: свою панель в правой колонке (HTML в песочнице без доступа к Omnex), запросы к объявленным API с ключами пользователя — ключи хранит сервер Omnex, — и MCP-серверы для Claude и Codex. Пользователь видит все разрешения до установки. Формат манифеста и API панели описаны в <a className="text-fg underline underline-offset-2" href="https://github.com/OmetovVlad/OMNEX/blob/main/backend/ADDONS.md" target="_blank" rel="noopener noreferrer">ADDONS.md</a>.</p>
      </>}
    </div>
  </section>
}
