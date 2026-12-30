import { AlertTriangle, Loader2, RefreshCw, Smartphone, Trash2 } from '../lib/icons'
import { useCallback, useEffect, useState } from 'react'
import { cacheSettings, cacheStats, clearCache, updateCacheSettings, type CacheSettings, type CacheStats } from '../lib/chat-cache'
import { plural } from '../lib/format'
import { resyncChatCache } from '../store'

/** Лимиты кэша в мегабайтах; 1024 показываем как 1 ГБ. */
const LIMITS = [50, 100, 250, 500, 1024]

function size(bytes: number) {
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(1)} ГБ`
  if (bytes >= 1024 ** 2) return `${Math.round(bytes / 1024 ** 2)} МБ`
  return `${Math.round(bytes / 1024)} КБ`
}

const limitLabel = (mb: number) => mb >= 1024 ? `${mb / 1024} ГБ` : `${mb} МБ`

function lastWrite(ms: number) {
  return new Date(ms).toLocaleString('ru-RU', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
}

/** Переключатель в стиле настроек Appearance: подпись слева, бегунок справа. */
function Toggle({ checked, disabled, label, onChange }: {
  checked: boolean; disabled?: boolean; label: string; onChange: (value: boolean) => void
}) {
  return (
    <button type="button" role="switch" aria-checked={checked} disabled={disabled} onClick={() => onChange(!checked)}
      className="flex w-full items-center gap-3 rounded-xl px-1 py-1.5 text-left disabled:opacity-50">
      <span className="min-w-0 flex-1 text-[13px]">{label}</span>
      <span className={`relative h-5 w-9 shrink-0 rounded-full transition-colors ${checked ? 'bg-accent' : 'bg-line'}`}>
        <span className={`absolute top-0.5 h-4 w-4 rounded-full bg-white shadow transition-all ${checked ? 'left-[18px]' : 'left-0.5'}`} />
      </span>
    </button>
  )
}

/** Компактная секция «Кэш на этом устройстве»: локальные копии чатов и изображений в IndexedDB браузера.
 *  Настройки локальные (localStorage), серверные prefs не затрагиваются. Всё внутри не бросает
 *  исключений: недоступная база просто показывается как «недоступно». */
export function DeviceCache() {
  const [settings, setSettings] = useState<CacheSettings>(() => cacheSettings())
  const [stats, setStats] = useState<CacheStats>()
  const [busy, setBusy] = useState(false) // на время любой действия все элементы секции заблокированы

  const refresh = useCallback(() => cacheStats().then(setStats), [])
  useEffect(() => { void refresh() }, [refresh])

  const patch = async (next: Partial<CacheSettings>) => {
    setBusy(true)
    try {
      await updateCacheSettings(next)
      setSettings(cacheSettings())
      await refresh()
    } finally {
      setBusy(false)
    }
  }

  /** Очистка только стирает данные; переподписку и загрузку изменений не запускает. */
  const wipe = async () => {
    if (!window.confirm('Удалить локальные копии чатов и изображений? На компьютере вся история сохранится.')) return
    setBusy(true)
    try {
      await clearCache()
      await refresh()
    } finally {
      setBusy(false)
    }
  }

  /** Полная синхронизация со страницы кнопки; запись в базу асинхронная — статистику обновляем дважды. */
  const resync = async () => {
    setBusy(true)
    try {
      await resyncChatCache()
      await refresh()
      window.setTimeout(() => void refresh(), 1000)
    } finally {
      setBusy(false)
    }
  }

  const on = settings.enabled
  return (
    <section aria-label="Кэш на этом устройстве" className="space-y-1.5 rounded-xl border border-line p-3">
      <div className="flex items-center gap-2">
        <Smartphone size={15} className="shrink-0 text-muted" />
        <h3 className="text-sm font-semibold">Кэш на этом устройстве</h3>
      </div>
      <p className="text-xs text-muted">
        После входа OMNEX сверяет сохранённые чаты с компьютером и загружает изменения. При выходе из аккаунта локальные копии удаляются.
      </p>

      <Toggle checked={settings.enabled} disabled={busy} label="Сохранять чаты"
        onChange={(value) => void patch({ enabled: value })} />
      <Toggle checked={settings.images} disabled={busy || !on} label="Сохранять изображения"
        onChange={(value) => void patch({ images: value })} />

      <div className="flex flex-wrap items-center gap-1.5 px-1">
        <span className="mr-1 text-xs text-faint">Лимит:</span>
        <div role="radiogroup" aria-label="Лимит кэша" className="flex flex-wrap gap-1">
          {LIMITS.map((mb) => (
            <button key={mb} type="button" role="radio" aria-checked={settings.limitMB === mb} disabled={busy || !on}
              onClick={() => void patch({ limitMB: mb })}
              className={`rounded-md border px-2 py-0.5 text-xs disabled:opacity-50 ${settings.limitMB === mb ? 'border-accent bg-accent/10 text-fg' : 'border-line text-muted hover:text-fg'}`}>
              {limitLabel(mb)}
            </button>
          ))}
        </div>
      </div>

      <div className="space-y-0.5 border-t border-line pt-1.5 text-xs text-faint">
        {stats && stats.available ? <>
          <div>{stats.chats} {plural(stats.chats, 'диалог', 'диалога', 'диалогов')} · {size(stats.bytes)}</div>
          <div>Изображения занимают {size(stats.mediaBytes)}</div>
          {stats.lastSync > 0 && <div>Последняя запись {lastWrite(stats.lastSync)}</div>}
        </> : stats ? (
          <div className="flex items-center gap-1.5 text-muted"><AlertTriangle size={13} className="shrink-0 text-warn" /> Локальное хранилище недоступно в этом браузере.</div>
        ) : (
          <div className="flex items-center gap-1.5"><Loader2 size={13} className="animate-spin" /> Считаем…</div>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <button type="button" disabled={busy || !on} onClick={() => void wipe()}
          className="inline-flex items-center gap-1.5 rounded-lg border border-line px-3 py-1.5 text-xs text-muted hover:bg-surface2 hover:text-fg disabled:opacity-50">
          {busy ? <Loader2 size={13} className="animate-spin" /> : <Trash2 size={13} />} Очистить кэш
        </button>
        <button type="button" disabled={busy || !on} onClick={() => void resync()}
          className="inline-flex items-center gap-1.5 rounded-lg border border-line px-3 py-1.5 text-xs hover:bg-surface2 disabled:opacity-50">
          <RefreshCw size={13} className={busy ? 'animate-spin' : ''} /> Синхронизировать заново
        </button>
      </div>
    </section>
  )
}