import { useEffect, useState, type ReactNode } from 'react'
import { api } from '../api'
import { ArrowRight, ArrowUpCircle, Check, ChevronDown, ExternalLink, LoaderCircle, Package, Palette, RotateCw, Sparkles, Terminal, X } from '../lib/icons'
import { closeWindow } from '../lib/windows'
import { plural, timeAgo } from '../lib/format'
import { packagePath, useMarketplace, type MarketPackage, type RemotePackage } from '../lib/marketplace'
import { useAddons, type ServerAddon } from '../lib/addons'
import { applyUpdateStatus, availableReleases, checkForUpdate, CLI_NAMES, dismissUpdate, isUpdating, openUpdate, startUpdate, useUpdate, type UpdateStatus, type UpdateTarget } from '../update'
import { useStore } from '../store'
import { button, errorBox, listBox, primary } from './Accounts'
import { RemoteDetails, type Selection } from './Marketplace'
import { Window, WindowBody } from './Window'

export function UpdateToast() {
  const notice = useUpdate((s) => s.notice)
  const [paused, setPaused] = useState(false)
  useEffect(() => {
    if (!notice.length || paused) return
    let timer: number | undefined
    const reset = () => {
      clearTimeout(timer)
      if (!document.hidden) timer = window.setTimeout(dismissUpdate, 12000)
    }
    reset()
    document.addEventListener('visibilitychange', reset)
    return () => { clearTimeout(timer); document.removeEventListener('visibilitychange', reset) }
  }, [notice, paused])

  if (!notice.length) return null
  return (
    <div role="status" className="fixed right-3 bottom-[max(12px,var(--sab))] z-[55] flex w-[340px] max-w-[calc(100vw-24px)] items-start gap-3 rounded-2xl border border-line bg-surface p-4 shadow-xl md:right-5 md:bottom-5"
      onMouseEnter={() => setPaused(true)} onMouseLeave={() => setPaused(false)}
      onFocus={() => setPaused(true)} onBlur={() => setPaused(false)}>
      <ArrowUpCircle size={20} className="shrink-0 text-accent" />
      <div className="min-w-0 flex-1 text-[13px]">
        <p className="text-sm font-medium">{notice.length === 1 ? 'Доступно обновление' : 'Доступны обновления'}</p>
        <p className="mt-1 wrap-anywhere text-muted">{notice.map((r) => r.id === 'omnex' ? r.name : `${r.name} ${r.version}`).join(', ')}</p>
        <button className="mt-2 inline-flex items-center gap-1 font-medium text-accent hover:underline" onClick={openUpdate}>
          Подробнее <ArrowRight size={13} />
        </button>
      </div>
      <button className="window-btn -mt-1 -mr-1" aria-label="Скрыть уведомление об обновлении"
        onClick={() => { setPaused(false); dismissUpdate() }}><X size={15} /></button>
    </div>
  )
}

const current = <span className="inline-flex items-center gap-1 text-xs text-muted"><Check size={14} className="text-ok" /> Актуально</span>
const spinner = <LoaderCircle size={15} className="animate-spin text-muted" />

function Row({ icon, name, version, next, action, error, children }: {
  icon: ReactNode; name: string; version: ReactNode; next?: string | null; action: ReactNode; error?: string | null; children?: ReactNode
}) {
  return (
    <div className="px-3 py-3.5 md:px-4">
      <div className="flex items-center gap-3">
        <span className="flex size-9 shrink-0 items-center justify-center rounded-xl border border-line bg-surface text-muted">{icon}</span>
        <div className="min-w-0 flex-1">
          <h3 className="text-sm font-medium wrap-anywhere">{name}</h3>
          <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-xs wrap-anywhere text-muted">
            {version}{next && <><ArrowRight size={12} /><span className="font-medium text-fg">{next}</span></>}
          </div>
        </div>
        <div className="shrink-0">{action}</div>
      </div>
      {error && <p role="alert" className="mt-2 text-xs wrap-anywhere text-bad">{error}</p>}
      {children}
    </div>
  )
}

function OmnexChanges({ status }: { status: UpdateStatus }) {
  const { latest, repo } = status
  const commits = latest?.commits ?? []
  const behind = latest?.behind
  return (
    <>
      {latest?.zip && <p className="mt-2 text-xs text-muted">При обновлении из архива OMNEX заменит файлы программы версией с GitHub. Чаты и настройки сохранятся.</p>}
      {commits.length > 0 && (
        <details className="group mt-2">
          <summary className="inline-flex cursor-pointer items-center gap-1 text-xs text-muted hover:text-fg">
            <ChevronDown size={13} className="-rotate-90 group-open:rotate-0" />
            Что нового {behind ? `· ${behind} ${plural(behind, 'коммит', 'коммита', 'коммитов')}` : ''}
          </summary>
          <ul className="mt-1 max-h-56 divide-y divide-line overflow-y-auto">
            {commits.map((c) => (
              <li key={c.sha} className="py-2">
                <div className="text-[13px] leading-snug wrap-anywhere">{c.title}</div>
                <div className="mt-0.5 flex items-center gap-1.5 text-xs text-muted">
                  {repo ? <a href={`https://github.com/${repo}/commit/${c.sha}`} target="_blank" rel="noreferrer" className="font-mono hover:underline">{c.sha}</a>
                    : <span className="font-mono">{c.sha}</span>}
                  <span className="truncate">· {c.author}</span>
                  <span className="shrink-0">· {timeAgo(Date.parse(c.date))}</span>
                </div>
              </li>
            ))}
          </ul>
          {behind != null && behind > commits.length && <div className="meta">И ещё {behind - commits.length}</div>}
        </details>
      )}
    </>
  )
}

type PackageCheck = { remote?: RemotePackage; error?: string; loading?: boolean }

async function checkPackage({ repo, manifest }: MarketPackage | ServerAddon): Promise<PackageCheck> {
  try {
    return { remote: await api<RemotePackage>(`/api/marketplace/package/${packagePath(repo)}?kind=${manifest.type}&summary=true`) }
  } catch (e) {
    return { error: (e as Error).message }
  }
}

function PackageRow({ pkg, check, onCheck, onOpen }: {
  pkg: MarketPackage | ServerAddon; check?: PackageCheck; onCheck: () => void; onOpen: () => void
}) {
  const { manifest } = pkg
  const remote = check?.remote
  const changed = remote && (pkg.revision !== remote.revision || pkg.commit !== remote.commit)
  const version = manifest.version
  const sameVersion = changed && version === remote.manifest.version
  const revision = (pkg.commit || pkg.revision).slice(0, 7)
  const latest = changed ? remote.commit || remote.revision : ''
  const action = remote && !changed ? current : (
    <button className={changed ? primary : button} onClick={changed ? onOpen : onCheck}>{changed ? 'Обновить…' : 'Проверить'}</button>
  )
  return <Row name={manifest.name} icon={manifest.type === 'theme' ? <Palette size={17} /> : <Package size={17} />}
    version={sameVersion ? `${version} · ${revision}` : version}
    next={changed ? sameVersion ? latest.slice(0, 7) : remote.manifest.version : null}
    action={check?.loading ? spinner : action} error={check?.error} />
}

export function UpdateDialog() {
  const status = useUpdate((s) => s.status)
  const running = useStore((s) => s.running.size > 0)
  const installed = useMarketplace((s) => s.installed)
  const addons = useAddons((s) => s.list)
  const [selected, setSelected] = useState<Selection | null>(null)
  const [checks, setChecks] = useState<Record<string, PackageCheck>>({})
  const [busy, setBusy] = useState<'check' | UpdateTarget | null>(null)
  const [error, setError] = useState('')
  const working = isUpdating(status)
  const checking = busy === 'check' || status?.state === 'checking'
  const active = working ? status?.target || 'omnex' : null
  const packages = [...installed, ...addons]
  const back = () => setSelected(null)

  const checkOne = async (pkg: MarketPackage | ServerAddon) => {
    setChecks((prev) => ({ ...prev, [pkg.repo]: { loading: true } }))
    const result = await checkPackage(pkg)
    setChecks((prev) => ({ ...prev, [pkg.repo]: result }))
  }

  const run = async (target: 'check' | UpdateTarget) => {
    setBusy(target)
    setError('')
    try {
      const result = target === 'check'
        ? (await Promise.all([checkForUpdate(), ...packages.map(checkOne)]))[0]
        : await startUpdate(target)
      // Обычно статус уже пришёл через WebSocket. Поздний HTTP-ответ не должен откатить прогресс.
      if (useUpdate.getState().status === status) applyUpdateStatus(result)
    } catch (e) { setError((e as Error).message) } finally { setBusy(null) }
  }

  const action = (id: UpdateTarget, available?: boolean, checked?: boolean) => {
    if (active === id || busy === id) return <span className="inline-flex items-center gap-1.5 text-xs text-muted">{spinner} Установка…</span>
    if (checking) return spinner
    if (available) return (
      <button className={primary} disabled={!!busy || working || running} onClick={() => void run(id)}
        aria-label={`Обновить ${id === 'omnex' ? 'OMNEX' : CLI_NAMES[id]}`}>Обновить</button>
    )
    return checked ? current : null
  }

  const hasUpdate = availableReleases(status).length > 0
  return (
    <Window id="update" title="Обновления" icon={<ArrowUpCircle size={17} />} onClose={() => closeWindow('update')}
      onBack={selected ? back : undefined} mobile="sheet" size={{ w: 560, h: 516 }} min={{ w: 380, h: 280 }}>
      <WindowBody className="pt-4">
        {selected && <RemoteDetails key={selected.repo} windowId="update" selection={selected}
          installed={installed.find((p) => p.repo === selected.repo)} onRemoved={back} />}
        <div hidden={!!selected} className="space-y-4">
          <div className="flex items-center justify-between gap-2">
            <span className="text-xs text-muted" role="status">
              {checking ? 'Проверяем версии…' : status?.checked ? `Проверено ${timeAgo(status.checked * 1000)}` : 'Версии ещё не проверены'}
            </span>
            <button className={button} disabled={!!busy || working || checking || Object.values(checks).some((c) => c.loading)}
              onClick={() => void run('check')}>
              <RotateCw size={14} className={checking ? 'animate-spin' : ''} /> Проверить все
            </button>
          </div>
          {error && <div role="alert" className={errorBox}>{error}</div>}
          {running && hasUpdate && !working && <p className="text-xs text-muted">Установка станет доступна, когда агенты закончат работу.</p>}
          <div className={listBox}>
            <Row icon={<img src="/logo.png" alt="" width={24} height={24} />} name="OMNEX"
              version={status?.current.short ? <><span className="font-mono">{status.current.short}</span>
                {status.current.date && <span>от {new Date(status.current.date).toLocaleDateString('ru-RU')}</span>}</> : status ? 'Установка из архива' : 'Загружаем версию…'}
              next={status?.available ? status.latest?.short : null}
              action={action('omnex', status?.available, !!status?.checked && !status.error)} error={status?.error}>
              {status?.state === 'error' && status.log && <details className="mt-2 text-xs text-muted">
                <summary className="cursor-pointer">Подробности</summary>
                <pre className="mt-1 max-h-48 overflow-auto whitespace-pre-wrap font-mono text-[11px]">{status.log}</pre>
              </details>}
              {active === 'omnex' && <p className="mt-2 text-xs text-muted">{status?.step || 'Установка обновления'}. Страница перезагрузится автоматически.</p>}
              {status?.available && active !== 'omnex' && <OmnexChanges status={status} />}
            </Row>
            {(['codex', 'claude'] as const).map((id) => {
              const cli = status?.cli?.[id]
              const missing = cli && !cli.current && !cli.error
              return <Row key={id} icon={id === 'codex' ? <Terminal size={18} /> : <Sparkles size={18} />} name={CLI_NAMES[id]}
                version={cli?.current || (missing ? 'Не установлен' : 'Версия неизвестна')} next={cli?.available ? cli.latest : null}
                action={action(id, cli?.available, !!cli?.current && !cli.error)} error={active !== id ? cli?.error : null} />
            })}
          </div>
          {packages.length > 0 && (
            <section>
              <h3 className="caption mb-2">Темы и аддоны</h3>
              <div className={listBox}>
                {packages.map((pkg) => <PackageRow key={pkg.repo} pkg={pkg} check={checks[pkg.repo]} onCheck={() => void checkOne(pkg)}
                  onOpen={() => setSelected({ repo: pkg.repo, kind: pkg.manifest.type })} />)}
              </div>
            </section>
          )}
          {status && !status.enabled && <p className="meta">Автопроверка выключена в настройках сервера. Для ручной проверки нажмите «Проверить все».</p>}
          {status?.repo && <a className="inline-flex items-center gap-1 text-xs text-muted hover:text-fg hover:underline"
            href={`https://github.com/${status.repo}/commits/${status.current.branch || 'main'}`} target="_blank" rel="noreferrer">
            История изменений OMNEX <ExternalLink size={12} />
          </a>}
        </div>
      </WindowBody>
    </Window>
  )
}
