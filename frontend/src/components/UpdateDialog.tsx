import { ArrowUpCircle, Check, LoaderCircle, RotateCw } from '../lib/icons'
import { useState } from 'react'
import { closeWindow } from '../lib/windows'
import { plural, timeAgo } from '../lib/format'
import { checkForUpdate, startUpdate, useUpdate, type UpdateStatus } from '../update'
import { errorBox, ghost, listBox, primary } from './Accounts'
import { Window, WindowBody } from './Window'

const when = (iso: string | null | undefined) => (iso ? timeAgo(Date.parse(iso)) : '')

function Progress({ status }: { status: UpdateStatus }) {
  const restarting = status.state === 'restarting'
  return (
    <div className="flex items-start gap-3 rounded-2xl border border-line bg-bg/50 px-4 py-3.5">
      <LoaderCircle size={20} className="mt-0.5 shrink-0 animate-spin text-accent" />
      <div className="min-w-0">
        <div className="text-sm font-medium">{restarting ? 'Перезапуск сервера…' : status.step || 'Обновление…'}</div>
        <div className="mt-0.5 text-xs text-muted">
          {restarting
            ? 'Страница обновится сама, как только OMNEX снова будет на связи.'
            : 'Можно закрыть окно — страница обновится сама, когда всё будет готово.'}
        </div>
      </div>
    </div>
  )
}

/** Окно «Обновление OMNEX»: что нового в main на GitHub и установка в один клик. */
export function UpdateDialog() {
  const status = useUpdate((s) => s.status)
  const [busy, setBusy] = useState<'check' | 'apply' | null>(null)
  const [error, setError] = useState('')
  const run = (kind: 'check' | 'apply', action: () => Promise<UpdateStatus>) => {
    setBusy(kind)
    setError('')
    action().catch((e) => setError((e as Error).message)).finally(() => setBusy(null))
  }

  const working = status?.state === 'updating' || status?.state === 'restarting'
  const latest = status?.latest
  const commits = latest?.commits ?? []
  const behind = latest?.behind
  const repoUrl = status?.repo ? `https://github.com/${status.repo}` : null
  const shownError = error || status?.error

  return (
    <Window id="update" title="Обновление OMNEX" onClose={() => closeWindow('update')} mobile="sheet" size={{ w: 540, h: 520 }} min={{ w: 380, h: 280 }}>
      <WindowBody className="space-y-4 pt-4">
        <div className="flex items-center gap-3 text-sm">
          <div className="min-w-0 flex-1">
            <div className="text-muted">Установленная версия</div>
            <div className="mt-0.5 font-mono text-[13px]">
              {status?.current.short ?? 'неизвестна (установка из архива)'}
              {status?.current.date && <span className="ml-2 font-sans text-xs text-faint">от {new Date(status.current.date).toLocaleDateString('ru-RU')}</span>}
            </div>
          </div>
          <button className={ghost} disabled={!!busy || working || status?.state === 'checking'} onClick={() => run('check', checkForUpdate)}>
            <RotateCw size={14} className={busy === 'check' || status?.state === 'checking' ? 'animate-spin' : ''} /> Проверить
          </button>
        </div>

        {shownError && (
          <div className={errorBox}>
            {shownError}
            {status?.state === 'error' && status.log && (
              <details className="mt-2 text-xs text-muted">
                <summary className="cursor-pointer">Подробности</summary>
                <pre className="mt-1 max-h-48 overflow-auto whitespace-pre-wrap font-mono text-[11px]">{status.log}</pre>
              </details>
            )}
          </div>
        )}

        {status && working && <Progress status={status} />}

        {status && !working && !status.available && status.checked && !status.error && (
          <div className="flex items-center gap-3 rounded-2xl border border-line bg-bg/50 px-4 py-3.5 text-sm">
            <Check size={18} className="shrink-0 text-ok" />
            <span className="min-w-0 flex-1">У вас последняя версия</span>
            <span className="meta shrink-0">проверено {timeAgo(status.checked * 1000)}</span>
          </div>
        )}

        {status?.available && !working && (
          <>
            <div className="text-sm">
              <span className="font-medium">
                {behind ? `Новых изменений: ${behind} ${plural(behind, 'коммит', 'коммита', 'коммитов')}` : 'Доступна последняя версия с GitHub'}
              </span>
              {latest?.zip && (
                <p className="mt-1 text-xs text-muted">
                  OMNEX установлен из архива: при обновлении файлы программы заменятся версией с GitHub. Настройки, чаты и данные
                  (backend/.env, backend/data) сохранятся.
                </p>
              )}
            </div>
            {commits.length > 0 && (
              <ul className={`${listBox} max-h-72 overflow-y-auto`}>
                {commits.map((c) => (
                  <li key={c.sha} className="px-3.5 py-2.5">
                    <div className="text-sm leading-snug">{c.title}</div>
                    <div className="mt-0.5 flex items-center gap-1.5 text-xs text-muted">
                      {repoUrl ? (
                        <a href={`${repoUrl}/commit/${c.sha}`} target="_blank" rel="noreferrer" className="font-mono hover:text-fg hover:underline">{c.sha}</a>
                      ) : <span className="font-mono">{c.sha}</span>}
                      <span>·</span>
                      <span className="truncate">{c.author}</span>
                      <span>·</span>
                      <span className="shrink-0">{when(c.date)}</span>
                    </div>
                  </li>
                ))}
              </ul>
            )}
            {behind != null && behind > commits.length && <div className="meta">и ещё {behind - commits.length}</div>}
            <div className="flex flex-wrap items-center gap-3">
              <button className={primary} disabled={!!busy} onClick={() => run('apply', startUpdate)}>
                {busy === 'apply' ? <LoaderCircle size={15} className="animate-spin" /> : <ArrowUpCircle size={15} />} Обновить
              </button>
              <span className="text-xs text-muted">Займёт около минуты; чаты и настройки сохранятся.</span>
            </div>
          </>
        )}

        {status && !status.enabled && (
          <p className="meta">Автоматическая проверка выключена (UPDATE_CHECK=false в backend/.env) — проверяйте кнопкой «Проверить».</p>
        )}
        {repoUrl && (
          <a href={`${repoUrl}/commits/main`} target="_blank" rel="noreferrer" className="meta inline-block hover:text-fg hover:underline">
            История изменений на GitHub
          </a>
        )}
      </WindowBody>
    </Window>
  )
}
