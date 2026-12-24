import { ArrowDownToLine, Check, ExternalLink, Loader2, Package, Palette, RefreshCw, Store, Trash2 } from '../lib/icons'
import { useEffect, useState, useSyncExternalStore } from 'react'
import { api } from '../api'
import { githubRepoUrl, installPackage, isV2, packagePath, removePackage, useMarketplace, type MarketPackage, type PackageKind, type RemotePackage } from '../lib/marketplace'
import { addonTool, installAddon, openAddonSettings, removeAddon, useAddons, type AddonV2Manifest, type ServerAddon } from '../lib/addons'
import { getThemeId, refreshTheme, setThemeId, subscribeTheme, systemTheme, themePreference, wantedTheme } from '../lib/theme'
import { closeWindow } from '../lib/windows'
import { toast, toggleTool, useStore } from '../store'
import { AddonIcon } from './AddonIcon'
import { ArgusCard, BuiltinAddons } from './ArgusCard'
import { useArgus } from '../lib/argus'
import { AddonPermissions } from './AddonSettings'
import { MarketplaceGuide } from './MarketplaceGuide'
import { ThemePreview } from './ThemePreview'
import { ThemeShot, ThemeThumb } from './ThemeMini'
import { Window, WindowBody } from './Window'

type Repo = { repo: string; description: string }
/** Карточка каталога: сервер дочитывает omnex.json, revision — его git-хеш (по нему видно обновление). */
type CatalogItem = Repo & { revision?: string; manifest?: RemotePackage['manifest'] }
type CatalogPage = { items: CatalogItem[]; more: boolean }
export type Selection = { repo: string; kind: PackageKind; local?: boolean }
type Tab = PackageKind | 'installed' | 'guide'

const TABS: [Tab, string][] = [['theme', 'Темы'], ['addon', 'Аддоны'], ['installed', 'Установлено'], ['guide', 'Как опубликовать']]
const BUTTON = 'rounded-lg border border-line px-3 py-1.5 text-sm text-fg hover:bg-surface2 disabled:opacity-50'
const PRIMARY = 'inline-flex items-center gap-1.5 rounded-lg bg-accent px-3 py-1.5 text-sm font-medium text-on-accent hover:bg-accent-hi'
const SMALL = 'inline-flex h-8 items-center gap-1.5 rounded-lg border border-line px-2.5 text-[13px] text-fg hover:bg-surface2 disabled:opacity-50'
const SMALL_PRIMARY = 'inline-flex h-8 items-center gap-1.5 rounded-lg bg-accent px-2.5 text-[13px] font-medium text-on-accent hover:bg-accent-hi disabled:opacity-60'

/** Тема или шаблоны v1 ставятся прямо из списка: те же проверки на сервере, что в «Подробнее». */
async function installFromGitHub(repo: string, kind: PackageKind) {
  const pkg = await api<RemotePackage>(`/api/marketplace/package/${packagePath(repo)}?kind=${kind}`)
  if (isV2(pkg.manifest)) throw new Error('Аддон с панелью или сетью ставится из «Подробнее» — там видны его разрешения.')
  installPackage(pkg as MarketPackage)
  refreshTheme(pkg.repo)
  return pkg as MarketPackage
}

const themeState = () => `${getThemeId()}|${wantedTheme()}|${systemTheme()}`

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

/** Карточка пакета: миниатюра темы, описание и действия — установить, обновить, применить, удалить. */
function PackageCard({ repo, description, revision, manifest: remote, kind, onOpen }: CatalogItem & { kind: PackageKind; onOpen: () => void }) {
  useSyncExternalStore(subscribeTheme, themeState)
  const key = repo.toLowerCase()
  const local = useMarketplace((state) => state.installed.find((entry) => entry.repo.toLowerCase() === key))
  const server = useAddons((state) => state.list.find((entry) => entry.repo.toLowerCase() === key))
  const [busy, setBusy] = useState(false)
  const manifest = remote ?? local?.manifest ?? server?.manifest
  const name = manifest?.name ?? repo.split('/')[1]
  const withPermissions = !!server || (!!manifest && isV2(manifest))
  const installed = withPermissions ? !!server : !!local
  const update = withPermissions
    ? !!(server && remote && remote.version !== server.manifest.version)
    : !!(local && revision && local.revision !== revision)
  const isTheme = kind === 'theme'
  const active = isTheme && getThemeId() === themePreference(repo)
  const tool = server ? addonTool(server.repo) : null

  const install = async () => {
    // Аддон с панелью, сетью или MCP — только после просмотра разрешений.
    if (withPermissions) return onOpen()
    setBusy(true)
    try {
      await installFromGitHub(repo, kind)
      toast(update ? `${name}: обновлено` : isTheme ? `Тема «${name}» установлена` : `Аддон «${name}» установлен`)
    } catch (e) { toast((e as Error).message) } finally { setBusy(false) }
  }
  const remove = async () => {
    try {
      if (server) {
        if (!confirm(`Удалить аддон «${name}» и его ключи с этого ПК?`)) return
        await removeAddon(server.repo)
      } else {
        if (active) setThemeId('omnex')
        removePackage(repo)
      }
      toast(`«${name}» удалён`)
    } catch (e) { toast((e as Error).message) }
  }

  return <article className="flex min-w-0 flex-col overflow-hidden rounded-xl border border-line bg-bg">
    {isTheme && <button type="button" onClick={onOpen} aria-label={`Подробнее: ${name}`}
      className="relative block aspect-[16/10] overflow-hidden border-b border-line/60 bg-surface">
      {manifest?.type === 'theme'
        ? <ThemeThumb repo={repo} manifest={manifest} mode={wantedTheme()} commit={remote ? undefined : local?.commit} />
        : <span className="flex h-full items-center justify-center text-faint"><Palette size={22} /></span>}
      {active && <span className="absolute top-2 left-2 inline-flex items-center gap-1 rounded-full bg-accent px-2 py-0.5 text-[11px] font-medium text-on-accent">
        <Check size={11} strokeWidth={3} /> Применена
      </span>}
    </button>}
    <div className="flex flex-1 flex-col items-start gap-1.5 p-3.5">
      <div className="flex w-full min-w-0 items-center gap-2">
        {!isTheme && (server ? <AddonIcon addon={server} size={16} /> : <Package size={16} className="shrink-0 text-muted" />)}
        <h3 className="min-w-0 truncate text-sm font-medium">{name}</h3>
        {manifest && <span className="meta shrink-0">v{manifest.version}</span>}
        {installed && <button className="-my-1 -mr-1.5 ml-auto flex size-7 shrink-0 items-center justify-center rounded-md text-faint hover:bg-surface2 hover:text-bad"
          onClick={() => void remove()} title="Удалить" aria-label={`Удалить: ${name}`}><Trash2 size={15} /></button>}
      </div>
      <RepoLink repo={repo} />
      {(manifest?.description || description) && <p className="line-clamp-3 text-[13px] wrap-anywhere text-muted">{manifest?.description || description}</p>}
      <div className="mt-auto flex w-full flex-wrap items-center gap-1.5 pt-2">
        {manifest && (!installed || update) && <button className={SMALL_PRIMARY} disabled={busy} onClick={() => void install()}
          title={withPermissions ? 'Сначала посмотрите, что получит аддон' : undefined}>
          {busy ? <Loader2 size={14} className="animate-spin" /> : update ? <RefreshCw size={14} /> : <ArrowDownToLine size={14} />}
          {update ? 'Обновить' : 'Установить'}{withPermissions ? '…' : ''}
        </button>}
        {isTheme && local && (active
          ? <button className={SMALL} onClick={() => setThemeId('omnex')} title="Вернуть стандартную тему OMNEX">Отключить</button>
          : <button className={update ? SMALL : SMALL_PRIMARY} onClick={() => setThemeId(themePreference(repo))}>Применить</button>)}
        {!isTheme && installed && !update && (tool && server?.manifest.panel
          ? <button className={SMALL} onClick={() => { if (useStore.getState().activeTool !== tool) toggleTool(tool); closeWindow('marketplace') }}>Открыть панель</button>
          : <span className="inline-flex h-8 items-center gap-1 px-1 text-[13px] text-ok"><Check size={14} /> Установлен</span>)}
        <button className={`${SMALL} border-transparent text-muted hover:text-fg`} onClick={onOpen}>Подробнее</button>
      </div>
    </div>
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
        {result.data.items.map((row) => <PackageCard key={row.repo} {...row} kind={kind} onOpen={() => onOpen(row.repo)} />)}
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
  const themeId = useSyncExternalStore(subscribeTheme, getThemeId)
  const { manifest, repo } = pkg
  // Тема v2 привязана к коммиту: новые шрифты или иконки приходят с новым коммитом при том же omnex.json.
  const current = installed?.revision === pkg.revision && installed?.commit === pkg.commit
  const isTheme = manifest.type === 'theme'
  const active = themeId === themePreference(repo)
  const install = () => {
    try {
      installPackage(pkg)
      refreshTheme(repo)
      toast(isTheme ? 'Тема установлена' : 'Аддон установлен')
    } catch { toast('Не удалось сохранить пакет') }
  }
  const remove = () => {
    try {
      if (active) setThemeId('omnex')
      removePackage(repo)
      onRemoved()
    } catch { toast('Не удалось удалить пакет') }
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
    {isTheme ? (<>
      {manifest.preview && <ThemeShot repo={repo} path={manifest.preview} commit={pkg.commit} />}
      <ThemePreview manifest={manifest} assets={pkg.assets} />
    </>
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
      {current && isTheme && <button className={active ? BUTTON : PRIMARY} onClick={() => setThemeId(active ? 'omnex' : themePreference(repo))}>{active ? 'Вернуть тему OMNEX' : 'Применить тему'}</button>}
      {current && !isTheme && <span className="text-sm text-ok">Установлено · доступно в поле ввода</span>}
      {onCheck && <button className={BUTTON} onClick={onCheck}>Проверить обновления</button>}
      {current && <button className={`${BUTTON} text-bad`} onClick={remove}>Удалить</button>}
    </div>
    {pkg.commit && <p className="meta">Коммит {pkg.commit.slice(0, 7)} · обновления ставятся только вручную</p>}
  </article>
}

/** Аддон v2: ставится на сервер с конкретного коммита; разрешения видны до установки. */
function AddonDetails({ repo, commit, manifest, server, onRemoved, windowId = 'marketplace' }: {
  repo: string; commit?: string; manifest: AddonV2Manifest; server?: ServerAddon; onRemoved: () => void; windowId?: string
}) {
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
      {current && manifest.panel && tool && <button className={PRIMARY} onClick={() => { if (activeTool !== tool) toggleTool(tool); closeWindow(windowId) }}>Открыть панель</button>}
      {server && <button className={BUTTON} onClick={() => openAddonSettings(server.repo)}>Настройки{server.settings.configured ? '' : ' · не заполнены'}</button>}
      {server && <button className={`${BUTTON} text-bad`} onClick={() => void remove()}>Удалить</button>}
    </div>
    {commit && <p className="meta">Коммит {commit.slice(0, 7)} · обновления ставятся только вручную</p>}
  </article>
}

export function RemoteDetails({ selection, installed, onRemoved, windowId }: {
  selection: Selection; installed?: MarketPackage; onRemoved: () => void; windowId?: string
}) {
  const { result, retry } = useRequest<RemotePackage>(`/api/marketplace/package/${packagePath(selection.repo)}?kind=${selection.kind}`)
  const server = useAddons((s) => s.list.find((a) => a.repo.toLowerCase() === selection.repo.toLowerCase()))
  if (!result) return <p role="status" className="text-sm text-muted">Читаем манифест GitHub…</p>
  if ('error' in result) return <Failed message={result.error} retry={retry} />
  const pkg = result.data
  if (isV2(pkg.manifest)) return <AddonDetails repo={pkg.repo} commit={pkg.commit} manifest={pkg.manifest} server={server} onRemoved={onRemoved} windowId={windowId} />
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
  const argusEnabled = useArgus((state) => !!state.status?.supported && !!state.status.enabled)
  const installedCount = installed.length + serverAddons.length + (argusEnabled ? 1 : 0)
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
            {argusEnabled && <ArgusCard />}
            {installed.filter((entry) => entry.manifest.type === 'theme').map((entry) => <PackageCard key={entry.repo} repo={entry.repo} description=""
              kind="theme" onOpen={() => setSelected({ repo: entry.repo, kind: 'theme', local: true })} />)}
            {serverAddons.map((entry) => <PackageCard key={entry.repo} repo={entry.repo} description=""
              kind="addon" onOpen={() => setSelected({ repo: entry.repo, kind: 'addon', local: true })} />)}
            {installed.filter((entry) => entry.manifest.type === 'addon').map((entry) => <PackageCard key={entry.repo} repo={entry.repo} description=""
              kind="addon" onOpen={() => setSelected({ repo: entry.repo, kind: 'addon', local: true })} />)}
          </div>
        ) : <p className="rounded-xl border border-dashed border-line p-6 text-sm text-muted">Пока нет установленных тем и аддонов.</p>
        : tab === 'guide' ? <MarketplaceGuide initialKind={guideKind} />
        : <>
          {tab === 'addon' && page === 1 && <BuiltinAddons />}
          <Catalog key={`${tab}:${page}`} kind={tab} page={page} setPage={setPage} onOpen={(repo) => setSelected({ repo, kind: tab })} onPublish={() => showTab('guide')} />
        </>}
    </WindowBody>
  </Window>
}
