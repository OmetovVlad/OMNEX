import { Clock, Play, X } from '../lib/icons'
import { useState } from 'react'
import { api } from '../api'
import { when } from '../lib/format'
import { ENGINE_NAME } from '../lib/sessions'
import { toast, useSessionAccountId, useStore } from '../store'
import type { AccountInfo, AgentEngine, LimitWait, SessionView } from '../types'

function profileName(accounts: AccountInfo[], engine: AgentEngine, id: string | null) {
  const own = accounts.filter((a) => a.engine === engine)
  const account = own.find((a) => a.id === id)
  if (engine === 'api') return account?.name || ENGINE_NAME.api
  return account && own.length > 1 ? `${ENGINE_NAME[engine]} · ${account.name}` : ENGINE_NAME[engine]
}

/** Ход оборвал лимит подписки: когда агент продолжит сам, и как продолжить раньше или отказаться. */
export function LimitWaitBar({ view }: { view: SessionView }) {
  const wait = useStore((s) => s.limitWaits[view.sid])
  if (!wait || view.state.running) return null
  return <Bar view={view} wait={wait} />
}

function Bar({ view, wait }: { view: SessionView; wait: LimitWait }) {
  const accounts = useStore((s) => s.accounts)
  const engine = view.engine || 'claude'
  const selected = useSessionAccountId(view.sid, engine)
  const [busy, setBusy] = useState(false)
  // Выбран другой профиль — на нём можно продолжить сразу, не набирая сообщение.
  const other = engine !== wait.engine || (selected !== null && selected !== wait.account)

  const act = async (path: string, method: string) => {
    setBusy(true)
    try {
      await api(`/api/sessions/${view.sid}/limit-wait${path}`, { method })
    } catch (e) {
      toast((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  const button = 'flex min-w-0 items-center gap-1 rounded-md px-2 py-1 max-md:py-2 disabled:opacity-50'

  return (
    <div className="mx-auto mb-1 layout-content shrink-0 px-3 md:px-6" data-limit-wait>
      <div role="status" className="rounded-xl border border-warn/40 bg-warn/[0.07] px-3 py-2 text-xs">
        <div className="flex items-start gap-2">
          <Clock size={14} className="mt-0.5 shrink-0 text-warn" />
          <div className="min-w-0 flex-1">
            <div className="text-fg">
              Лимит {profileName(accounts, wait.engine, wait.account)} исчерпан. Агент продолжит сам <b>{when(wait.until)}</b>.
            </div>
            <div className="mt-0.5 text-faint">Если продолжите раньше, с этого или другого профиля, автопродолжение отменится.</div>
          </div>
        </div>
        <div className="mt-1.5 flex flex-wrap gap-1.5 pl-[22px]">
          {other && (
            <button type="button" disabled={busy} onClick={() => act('/resume', 'POST')} className={`${button} bg-accent text-on-accent hover:bg-accent-hi`}>
              <Play size={12} className="shrink-0" /> <span className="truncate">Продолжить сейчас с {profileName(accounts, engine, selected)}</span>
            </button>
          )}
          <button type="button" disabled={busy} onClick={() => act('', 'DELETE')} className={`${button} bg-surface2 hover:bg-line`}>
            <X size={12} className="shrink-0" /> Не продолжать
          </button>
        </div>
      </div>
    </div>
  )
}
