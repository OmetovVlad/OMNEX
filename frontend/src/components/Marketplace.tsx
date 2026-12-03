import { ArrowDownToLine, ExternalLink, Package, Palette, Store } from 'lucide-react'
import { useEffect, useState, useSyncExternalStore } from 'react'
import { api } from '../api'
import { githubRepoUrl, installPackage, isV2, removePackage, useMarketplace, type MarketPackage, type PackageKind, type RemotePackage } from '../lib/marketplace'
import { addonTool, installAddon, openAddonSettings, removeAddon, useAddons, type AddonV2Manifest, type ServerAddon } from '../lib/addons'
import { getPref, setPref, subscribeTheme, themePreference } from '../lib/theme'
import { closeWindow } from '../lib/windows'
import { toast, toggleTool, useStore } from '../store'
import { AddonIcon } from './AddonIcon'
import { AddonPermissions } from './AddonSettings'
import { MarketplaceGuide } from './MarketplaceGuide'
import { Window, WindowBody } from './Window'

type Repo = { repo: string; description: string }
type CatalogPage = { items: Repo[]; more: boolean }
type Selection = { repo: string; kind: PackageKind; local?: boolean }
type Tab = PackageKind | 'installed' | 'guide'

const TABS: [Tab, string][] = [['theme', 'Темы'], ['addon', 'Аддоны'], ['installed', 'Установлено'], ['guide', 'Как опубликовать']]
const BUTTON = 'rounded-lg border border-line px-3 py-1.5 text-sm text-fg hover:bg-surface2 disabled:opacity-50'
const PRIMARY = 'inline-flex items-center gap-1.5 rounded-lg bg-accent px-3 py-1.5 text-sm font-medium text-on-accent hover:bg-accent-hi'

function useRequest<T>(path: string) {
  const [attempt, setAttempt] = useState(0)
  const [result, setResult] = useState<{ data: T } | { error: string } | null>(null)
  useEffect(() => {
    const controller = new AbortController()
    api<T>(path, { signal: controller.signal }).then((data) => {
      if (!controller.signal.aborted) setResult({ data })
    }).catch((error: Error) => {
      if (!controller.signal.aborted) setResult({ error: error.message })
    })
    return () => controller.abort()
  }, [path, attempt])
  return { result, retry: () => { setResult(null); setAttempt((value) => value + 1) } }
}

function Failed({ message, retry }: { message: string; retry: () => void }) {
  return <div role="alert" className="space-y-3 rounded-xl border border-line p-4 text-sm">
    <p>{message}</p>
    <button className={BUTTON} onClick={retry}>Повторить</button>
  </div>
}

function RepoLink({ repo }: { repo: string }) {
  return <a href={githubRepoUrl(repo)} target="_blank" rel="noopener noreferrer" className="inline-flex max-w-full items-center gap-1 text-xs break-all text-muted hover:text-fg hover:underline">
    {repo} <ExternalLink size={12} className="shrink-0" />
  </a>
}

function Card({ repo, name, description, kind, onOpen }: Repo & { name: string; kind: PackageKind; onOpen: () => void }) {
  const Icon = kind === 'theme' ? Palette : Package
  return <article className="flex min-w-0 flex-col items-start gap-2 rounded-xl border border-line bg-bg p-3.5">
    <div className="flex min-w-0 items-center gap-2">
      <Icon size={16} className="shrink-0 text-muted" />
      <h3 className="min-w-0 text-sm font-medium wrap-anywhere">{name}</h3>
    </div>
    <RepoLink repo={repo} />
    {description && <p className="text-sm wrap-anywhere text-muted">{description}</p>}
    <button onClick={onOpen} className={`${BUTTON} mt-auto`} aria-label={`Подробнее: ${name}`}>Подробнее</button>
  </article>
}

function Catalog({ kind, page, setPage, onOpen, onPublish }: { kind: PackageKind; page: number; setPage: (page: number) => void; onOpen: (repo: string) => void; onPublish: () => void }) {
  const { result, retry } = useRequest<CatalogPage>(`/api/marketplace/catalog?kind=${kind}&page=${page}`)
  if (!result) return <p role="status" className="text-sm text-muted">Загружаем каталог GitHub…</p>
  if ('error' in result) return <Failed message={result.error} retry={retry} />
  return <>
    <p className="mb-4 text-xs text-muted">Публикации сообщества на GitHub. Перед установкой проверьте автора и содержимое.</p>
    {result.data.items.length ? (
      <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,240px),1fr))] gap-3">
        {result.data.items.map((row) => <Card key={row.repo} {...row} name={row.repo.split('/')[1]} kind={kind} onOpen={() => onOpen(row.repo)} />)}
      </div>
    ) : <p className="rounded-xl border border-dashed border-line p-6 text-sm text-muted">
      Пока нет публикаций. <button type="button" onClick={onPublish} className="text-fg underline underline-offset-2">Как добавить {kind === 'theme' ? 'свою тему' : 'свой плагин'}</button>
    </p>}
    {(page > 1 || result.data.more) && <div className="mt-4 flex items-center justify-between gap-2 text-sm text-muted">
      <button className={BUTTON} onClick={() => setPage(page - 1)} disabled={page === 1}>Назад</button>
      <span>Страница {page}</span>
      <button className={BUTTON} onClick={() => setPage(page + 1)} disabled={!result.data.more}>Дальше</button>
    </div>}
  </>
}

function Details({ pkg, installed, onCheck, onRemoved }: { pkg: MarketPackage; installed?: MarketPackage; onCheck?: () => void; onRemoved: () => void }) {
  const pref = useSyncExternalStore(subscribeTheme, getPref)
  const { manifest, repo } = pkg
  const current = installed?.revision === pkg.revision
  const isTheme = manifest.type === 'theme'
  const active = pref === themePreference(repo)
  const install = () => {
    try {
      installPackage(pkg)
      if (active) setPref(isTheme ? themePreference(repo) : 'system')
      toast(isTheme ? 'Тема установлена' : 'Аддон установлен')
    } catch { toast('Не удалось сохранить пакет в этом браузере') }
  }
  const remove = () => {
    try {
      if (active) setPref('system')
      removePackage(repo)
      onRemoved()
    } catch { toast('Не удалось удалить пакет из этого браузера') }
  }
  return <article className="space-y-4 rounded-xl border border-line bg-bg p-4">
    <div className="space-y-1">
      <div className="flex flex-wrap items-baseline gap-2">
        <h3 className="font-semibold wrap-anywhere">{manifest.name}</h3>
        <span className="meta">v{manifest.version}</span>
      </div>
      <RepoLink repo={repo} />
      <p className="mt-2 text-sm wrap-anywhere text-muted">{manifest.description}</p>
    </div>
    {isTheme ? (
      <div className="space-y-2 rounded-lg border p-4" style={{ backgroundColor: manifest.colors.bg, color: manifest.colors.fg, borderColor: manifest.colors.line }}>
        <p className="text-sm font-medium">Предпросмотр · {manifest.base === 'dark' ? 'тёмная основа' : 'светлая основа'}</p>
        <div className="flex flex-wrap items-center gap-2">
          {(['side', 'surface', 'surface2', 'muted', 'accent'] as const).map((key) => (
            <span key={key} title={key} className="size-6 rounded-full border" style={{ backgroundColor: manifest.colors[key], borderColor: manifest.colors.line }} />
          ))}
          <span className="rounded-md px-2 py-1 text-xs" style={{ backgroundColor: manifest.colors.accent, color: manifest.colors['on-accent'] }}>Акцент</span>
        </div>
      </div>
    ) : (
      <div className="space-y-2">
        <p className="text-xs text-muted">Шаблон вставляется в черновик чата, но не отправляется автоматически. Проверьте текст перед отправкой.</p>
        {manifest.actions.map((action, index) => <details key={index} className="rounded-lg border border-line px-3 py-2 text-sm">
          <summary className="cursor-pointer wrap-anywhere">{action.label}</summary>
          <pre className="mt-2 max-h-48 overflow-auto text-xs wrap-anywhere whitespace-pre-wrap text-muted">{action.text}</pre>
        </details>)}
      </div>
    )}
    <div className="flex flex-wrap items-center gap-2">
      {!current && <button className={PRIMARY} onClick={install}><ArrowDownToLine size={14} /> {installed ? 'Обновить' : 'Установить'}</button>}
      {current && isTheme && <button className={active ? BUTTON : PRIMARY} onClick={() => setPref(active ? 'system' : themePreference(repo))}>{active ? 'Вернуть системную тему' : 'Применить тему'}</button>}
      {current && !isTheme && <span className="text-sm text-ok">Установлено · доступно в поле ввода</span>}
      {onCheck && <button className={BUTTON} onClick={onCheck}>Проверить обновления</button>}
      {current && <button className={`${BUTTON} text-bad`} onClick={remove}>Удалить</button>}
    </div>
  </article>
}

/** Аддон v2: ставится на сервер с конкретного коммита; разрешения видны до установки. */
function AddonDetails({ repo, commit, manifest, server, onRemoved }: { repo: string; commit?: string; manifest: AddonV2Manifest; server?: ServerAddon; onRemoved: () => void }) {
  const [busy, setBusy] = useState(false)
  const activeTool = useStore((s) => s.activeTool)
  const current = !!server && (!commit || server.commit === commit)
  const install = async () => {
    if (!commit) return
    setBusy(true)
    try {
      const addon = await installAddon(repo, commit)
      toast(server ? `${manifest.name} обновлён` : `${manifest.name} установлен`)
      if (!addon.settings.configured) openAddonSettings(addon.repo)
    } catch (e) { toast((e as Error).message) } finally { setBusy(false) }
  }
  const remove = async () => {
    if (!server || !confirm(`Удалить аддон «${manifest.name}» и его ключи с этого ПК?`)) return
    try { await removeAddon(server.repo); onRemoved() } catch (e) { toast((e as Error).message) }
  }
  const tool = server ? addonTool(server.repo) : null
  return <article className="space-y-4 rounded-xl border border-line bg-bg p-4">
    <div className="flex items-start gap-3">
      <span className="flex size-10 shrink-0 items-center justify-center rounded-xl border border-line bg-surface">{server ? <AddonIcon addon={server} size={20} /> : <Package size={20} />}</span>
      <div className="min-w-0 space-y-1">
        <div className="flex flex-wrap items-baseline gap-2">
          <h3 className="font-semibold wrap-anywhere">{manifest.name}</h3>
          <span className="meta">v{manifest.version}</span>
          {server && !current && <span className="meta">· установлена v{server.manifest.version}</span>}
        </div>
        <RepoLink repo={repo} />
        <p className="mt-2 text-sm wrap-anywhere text-muted">{manifest.description}</p>
      </div>
    </div>
    <section className="space-y-2">
      <h4 className="caption">Что получит аддон</h4>
      <AddonPermissions manifest={manifest} />
    </section>
    {manifest.actions.length > 0 && <section className="space-y-2">
      <h4 className="caption">Шаблоны для чата</h4>
      {manifest.actions.map((action, index) => <details key={index} className="rounded-lg border border-line px-3 py-2 text-sm">
        <summary className="cursor-pointer wrap-anywhere">{action.label}</summary>
        <pre className="mt-2 max-h-48 overflow-auto text-xs wrap-anywhere whitespace-pre-wrap text-muted">{action.text}</pre>
      </details>)}
    </section>}
    <div className="flex flex-wrap items-center gap-2">
      {!current && commit && <button className={PRIMARY} disabled={busy} onClick={() => void install()}><ArrowDownToLine size={14} /> {busy ? 'Устанавливаем…' : server ? 'Обновить' : 'Установить'}</button>}
      {current && manifest.panel && tool && <button className={PRIMARY} onClick={() => { if (activeTool !== tool) toggleTool(tool); closeWindow('marketplace') }}>Открыть панель</button>}
      {server && <button className={BUTTON} onClick={() => openAddonSettings(server.repo)}>Настройки{server.settings.configured ? '' : ' · не заполнены'}</button>}
      {server && <button className={`${BUTTON} text-bad`} onClick={() => void remove()}>Удалить</button>}
    </div>
    {commit && <p className="meta">Коммит {commit.slice(0, 7)} · обновления ставятся только вручную</p>}
  </article>
}

function RemoteDetails({ selection, installed, onRemoved }: { selection: Selection; installed?: MarketPackage; onRemoved: () => void }) {
  const path = selection.repo.split('/').map(encodeURIComponent).join('/')
  const { result, retry } = useRequest<RemotePackage>(`/api/marketplace/package/${path}?kind=${selection.kind}`)
  const server = useAddons((s) => s.list.find((a) => a.repo.toLowerCase() === selection.repo.toLowerCase()))
  if (!result) return <p role="status" className="text-sm text-muted">Читаем манифест GitHub…</p>
  if ('error' in result) return <Failed message={result.error} retry={retry} />
  const pkg = result.data
  if (isV2(pkg.manifest)) return <AddonDetails repo={pkg.repo} commit={pkg.commit} manifest={pkg.manifest} server={server} onRemoved={onRemoved} />
  return <Details pkg={pkg as MarketPackage} installed={installed} onRemoved={onRemoved} />
}

export function Marketplace() {
  const [tab, setTab] = useState<Tab>('theme')
  const [page, setPage] = useState(1)
  const [guideKind, setGuideKind] = useState<PackageKind>('theme')
  const [selected, setSelected] = useState<Selection | null>(null)
  const installed = useMarketplace((state) => state.installed)
  const serverAddons = useAddons((state) => state.list)
  const serverSelected = selected?.local ? serverAddons.find((a) => a.repo.toLowerCase() === selected.repo.toLowerCase()) : undefined
  const installedCount = installed.length + serverAddons.length
  const current = selected ? installed.find((entry) => entry.repo.toLowerCase() === selected.repo.toLowerCase()) : undefined
  const back = () => setSelected(null)
  const showTab = (next: Tab) => {
    if (next === 'guide' && (tab === 'theme' || tab === 'addon')) setGuideKind(tab)
    setTab(next)
    setPage(1)
    back()
  }

  return <Window id="marketplace" title="Маркетплейс" subtitle="Темы и аддоны с GitHub" icon={<Store size={17} />}
    size={{ w: 740, h: 590 }} onClose={() => closeWindow('marketplace')} onBack={selected ? back : undefined}>
    <div className="flex flex-wrap items-center gap-1 border-b border-line px-4 py-2" aria-label="Разделы маркетплейса">
      {TABS.map(([value, title]) => <button key={value} aria-pressed={tab === value}
        className={`tab-pill ${tab === value ? 'is-active' : ''}`}
        onClick={() => showTab(value)}>
        {title}{value === 'installed' && installedCount > 0 ? ` · ${installedCount}` : ''}
      </button>)}
    </div>
    <WindowBody className="pt-4">
      {selected ? serverSelected ? (
        <div className="space-y-3">
          <AddonDetails repo={serverSelected.repo} manifest={serverSelected.manifest} server={serverSelected} onRemoved={back} />
          <button className={BUTTON} onClick={() => setSelected({ ...selected, local: false })}>Проверить обновления</button>
        </div>
      ) : selected.local && current ? (
        <Details pkg={current} installed={current} onRemoved={back} onCheck={() => setSelected({ ...selected, local: false })} />
      ) : <RemoteDetails key={`${selected.kind}:${selected.repo}`} selection={selected} installed={current} onRemoved={back} />
        : tab === 'installed' ? installedCount ? (
          <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,240px),1fr))] gap-3">
            {serverAddons.map((entry) => <Card key={entry.repo} repo={entry.repo} name={entry.manifest.name} description={entry.manifest.description}
              kind="addon" onOpen={() => setSelected({ repo: entry.repo, kind: 'addon', local: true })} />)}
            {installed.map((entry) => <Card key={entry.repo} repo={entry.repo} name={entry.manifest.name} description={entry.manifest.description}
              kind={entry.manifest.type} onOpen={() => setSelected({ repo: entry.repo, kind: entry.manifest.type, local: true })} />)}
          </div>
        ) : <p className="rounded-xl border border-dashed border-line p-6 text-sm text-muted">В этом браузере пока нет установленных тем и аддонов.</p>
        : tab === 'guide' ? <MarketplaceGuide initialKind={guideKind} />
        : <Catalog key={`${tab}:${page}`} kind={tab} page={page} setPage={setPage} onOpen={(repo) => setSelected({ repo, kind: tab })} onPublish={() => showTab('guide')} />}
    </WindowBody>
  </Window>
}
