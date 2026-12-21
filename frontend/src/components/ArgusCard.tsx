import { ExternalLink, Gauge, Loader2, Trash2 } from '../lib/icons'
import { useEffect, useState } from 'react'
import { ARGUS_REPO, ARGUS_TOOL, loadArgus, saveArgus, useArgus } from '../lib/argus'
import { closeWindow } from '../lib/windows'
import { toast, toggleTool, useStore } from '../store'

const SMALL = 'inline-flex h-8 items-center gap-1.5 rounded-lg border border-line px-2.5 text-[13px] text-fg hover:bg-surface2 disabled:opacity-50'
const SMALL_PRIMARY = 'inline-flex h-8 items-center gap-1.5 rounded-lg bg-accent px-2.5 text-[13px] font-medium text-on-accent hover:bg-accent-hi disabled:opacity-60'

function openPanel() {
  if (useStore.getState().activeTool !== ARGUS_TOOL) toggleTool(ARGUS_TOOL)
  closeWindow('marketplace')
}

/** Встроенная интеграция в каталоге: видна, только если Omnex работает на Windows. */
export function ArgusCard() {
  const status = useArgus((s) => s.status)
  const loaded = useArgus((s) => s.loaded)
  const [busy, setBusy] = useState(false)
  useEffect(() => { if (!loaded) void loadArgus() }, [loaded])
  if (!status?.supported) return null

  const enable = async () => {
    setBusy(true)
    try {
      await saveArgus({ enabled: true })
      toast('Виджет Argus добавлен в панель инструментов')
      openPanel()
    } catch (e) { toast((e as Error).message) } finally { setBusy(false) }
  }
  const disable = async () => {
    if (!confirm('Отключить виджет Argus? Агенты потеряют MCP Argus, а сам Argus останется на этом ПК.')) return
    try { await saveArgus({ enabled: false }); toast('Виджет Argus отключён') } catch (e) { toast((e as Error).message) }
  }

  return <article className="flex min-w-0 flex-col overflow-hidden rounded-xl border border-line bg-bg">
    <div className="flex flex-1 flex-col items-start gap-1.5 p-3.5">
      <div className="flex w-full min-w-0 items-center gap-2">
        <Gauge size={16} className="shrink-0 text-accent" />
        <h3 className="min-w-0 truncate text-sm font-medium">Argus — нагрузка ПК</h3>
        <span className="meta shrink-0">Windows</span>
        {status.enabled && <button className="-my-1 -mr-1.5 ml-auto flex size-7 shrink-0 items-center justify-center rounded-md text-faint hover:bg-surface2 hover:text-bad"
          onClick={() => void disable()} title="Отключить" aria-label="Отключить: Argus"><Trash2 size={15} /></button>}
      </div>
      <a href={status.homepage} target="_blank" rel="noopener noreferrer" className="inline-flex max-w-full items-center gap-1 text-xs break-all text-muted hover:text-fg hover:underline">
        {ARGUS_REPO} <ExternalLink size={12} className="shrink-0" />
      </a>
      <p className="text-[13px] text-muted">
        Следите за нагрузкой на процессор, память, видеокарту, диски и сеть. В панели можно найти и завершить отдельный процесс Windows.
      </p>
      <details className="w-full text-[13px]">
        <summary className="cursor-pointer text-muted hover:text-fg">Что получит интеграция</summary>
        <ul className="mt-1.5 list-disc space-y-1 pl-4 text-muted">
          <li>Скачает Argus с GitHub, когда вы выберете способ: портативный в папку Omnex или установщик. Файл проверяется по SHA-256.</li>
          <li>Запускает Argus в трее этого ПК и читает его замеры через <code>argus.exe --mcp</code>.</li>
          <li>Подключает MCP-сервер <code>argus</code> к Claude и Codex: процессы, нагрузка, история, службы, автозагрузка. Только чтение; выключается в панели.</li>
          <li>Показывает в Omnex процессы текущего сеанса Windows. По вашему подтверждению Omnex принудительно завершает выбранный процесс. Несохранённые данные могут быть потеряны.</li>
        </ul>
      </details>
      <div className="mt-auto flex w-full flex-wrap items-center gap-1.5 pt-2">
        {status.enabled
          ? <button className={SMALL} onClick={openPanel}>Открыть панель</button>
          : <button className={SMALL_PRIMARY} disabled={busy} onClick={() => void enable()}>
            {busy ? <Loader2 size={14} className="animate-spin" /> : <Gauge size={14} />} Подключить
          </button>}
        {status.app && <span className="meta">Argus {status.app.version ?? ''} · {status.app.kind === 'portable' ? 'портативный' : 'установлен'}</span>}
      </div>
    </div>
  </article>
}

/** Блок «Встроенные интеграции» над каталогом сообщества. */
export function BuiltinAddons() {
  const supported = useArgus((s) => !!s.status?.supported)
  const loaded = useArgus((s) => s.loaded)
  useEffect(() => { if (!loaded) void loadArgus() }, [loaded])
  if (!supported) return null
  return <section aria-label="Встроенные интеграции" className="mb-5 space-y-2">
    <h3 className="caption">Встроенные интеграции</h3>
    <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,240px),1fr))] gap-3">
      <ArgusCard />
    </div>
  </section>
}
