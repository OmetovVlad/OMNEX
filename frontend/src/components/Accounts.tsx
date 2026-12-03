import { Check, Clipboard, ExternalLink, Pencil, Plus, RotateCw, Trash2 } from 'lucide-react'
import { useEffect, useState, type FormEvent, type ReactNode } from 'react'
import { api } from '../api'
import { ENGINES, ENGINE_NAME } from '../lib/sessions'
import { applyAccounts, refreshAccounts, saveAccountLogin, setDefaultAccount, toast, useStore } from '../store'
import type { AccountInfo, AccountLogin, AccountsState, Engine } from '../types'
import { Window, WindowBody } from './Window'
import { AccountAvatar } from './AccountAvatar'
import { AccountUsage } from './Limits'

/** Плавающее окно (на телефоне — нижняя шторка) с прокручиваемым содержимым. */
export function Frame({ id, title, onClose, onBack, children }: { id: string; title: ReactNode; onClose: () => void; onBack?: () => void; children: ReactNode }) {
  return (
    <Window id={id} title={title} onClose={onClose} onBack={onBack} mobile="sheet" size={{ w: 580, h: 640 }} min={{ w: 400, h: 300 }}>
      <WindowBody className="pt-4">{children}</WindowBody>
    </Window>
  )
}

/** Строка списка с аватаром: имя, бейдж, строка состояния и действия справа. */
export function ListRow({ avatar, name, badge, meta, actions, children }: { avatar: ReactNode; name: ReactNode; badge?: ReactNode; meta: ReactNode; actions: ReactNode; children?: ReactNode }) {
  return (
    <div className="px-3.5 py-3">
      <div className="flex items-center gap-3">
        {avatar}
        <div className="min-w-0 flex-1">
          <div className="flex min-w-0 items-center gap-2">
            <span className="min-w-0 truncate text-sm font-medium">{name}</span>
            {badge}
          </div>
          <div className="mt-0.5 flex min-w-0 items-center gap-1.5 text-xs text-muted">{meta}</div>
        </div>
        <div className="flex shrink-0 items-center gap-0.5">{actions}</div>
      </div>
      {children}
    </div>
  )
}

export const DefaultBadge = () => <span className="shrink-0 rounded-full border border-line bg-surface2 px-1.5 text-[10.5px] leading-[18px] text-muted">по умолчанию</span>
export const StatusDot = ({ tone }: { tone: string }) => <span aria-hidden="true" className={`h-1.5 w-1.5 shrink-0 rounded-full ${tone.replace('text-', 'bg-')}`} />
export const listBox = 'divide-y divide-line overflow-hidden rounded-2xl border border-line bg-bg/50'

export const STATUS = {
  ok: ['Вход выполнен', 'text-ok'],
  logged_out: ['Требуется вход', 'text-muted'],
  expired: ['Вход истёк', 'text-warn'],
  error: ['Ошибка проверки', 'text-bad'],
} as const
export const button = 'inline-flex h-8 items-center gap-1.5 rounded-full border border-line px-3 text-[13px] hover:bg-surface2 disabled:opacity-50'
export const primary = 'inline-flex h-8 items-center gap-1.5 rounded-full bg-accent px-3.5 text-[13px] font-medium text-on-accent hover:bg-accent-hi disabled:opacity-50'
export const ghost = 'inline-flex h-8 items-center gap-1.5 rounded-full px-2.5 text-[13px] text-muted hover:bg-surface2 hover:text-fg disabled:opacity-50'
export const iconButton = 'flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-muted hover:bg-surface2 hover:text-fg disabled:opacity-40'
export const dangerIcon = 'flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-muted hover:bg-bad/10 hover:text-bad disabled:opacity-40'
export const input = 'h-10 w-full rounded-xl border border-line bg-bg px-3 text-sm text-fg outline-none placeholder:text-faint focus:border-muted'
export const fieldLabel = 'block space-y-1.5 text-[13px] text-muted'
export const errorBox = 'mb-4 rounded-xl border border-bad/30 bg-bad/5 px-3 py-2 text-sm text-bad'
const isWaiting = (job?: AccountLogin) => job?.state === 'starting' || job?.state === 'waiting_user'
type Editor = { engine: Engine; id?: string } | null

export function Accounts({ onClose }: { onClose: () => void }) {
  const accounts = useStore((s) => s.accounts)
  const logins = useStore((s) => s.accountLogins)
  const [editor, setEditor] = useState<Editor>(null)
  const [name, setName] = useState('')

  const [loginId, setLoginId] = useState<string | null>(null)
  const [deleteId, setDeleteId] = useState<string | null>(null)
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const job = loginId ? logins[loginId] : undefined
  const loginAccount = accounts.find((a) => a.id === loginId)
  const deleting = accounts.find((a) => a.id === deleteId)
  const waiting = isWaiting(job)

  useEffect(() => {
    refreshAccounts().catch((e) => toast(e.message))
  }, [])

  useEffect(() => {
    if (!loginId || !waiting) return
    let active = true
    const poll = async () => {
      try {
        const state = await api<AccountLogin>(`/api/accounts/${loginId}/login`)
        if (active) saveAccountLogin(state)
      } catch (e) {
        if (active) setError((e as Error).message)
      }
    }
    const timer = window.setInterval(poll, 1500)
    return () => { active = false; clearInterval(timer) }
  }, [loginId, waiting])

  const action = async (run: () => Promise<void>) => {
    setError('')
    setBusy(true)
    try {
      await run()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  const showLogin = (id: string) => {
    setLoginId(id)
    setCode('')
    setError('')
  }
  const startLogin = async (path: string, json?: { engine: Engine; name: string }) => {
    const login = await api<AccountLogin>(path, { method: 'POST', json })
    saveAccountLogin(login)
    showLogin(login.id)
  }
  const save = (event: FormEvent) => {
    event.preventDefault()
    if (!editor || !name.trim() || busy) return
    void action(async () => {
      if (editor.id) {
        applyAccounts(await api<AccountsState>(`/api/accounts/${editor.id}`, { method: 'PATCH', json: { name } }))
      } else {
        await startLogin('/api/accounts', { engine: editor.engine, name })
      }
      setEditor(null)
    })
  }
  const edit = (engine: Engine, account?: AccountInfo) => {
    setEditor({ engine, id: account?.id })
    setName(account?.name || '')
    setError('')
  }
  const sendCode = (event: FormEvent) => {
    event.preventDefault()
    if (!job || !code.trim() || busy) return
    void action(async () => {
      saveAccountLogin(await api<AccountLogin>(`/api/accounts/${job.id}/login/code`, { method: 'POST', json: { code } }))
      setCode('')
    })
  }
  const heading = editor ? (editor.id ? 'Переименовать аккаунт' : `Добавить аккаунт ${ENGINE_NAME[editor.engine]}`)
    : deleting ? 'Удалить аккаунт' : job ? `Вход${loginAccount ? ` · ${loginAccount.name}` : ''}` : 'Аккаунты'
  const back = () => {
    setEditor(null)
    setLoginId(null)
    setDeleteId(null)
    setError('')
    setCode('')
  }

  const sub = editor ? (editor.id ? undefined : 'Откроется страница входа — после подтверждения аккаунт появится в списке.')
    : deleting || job ? undefined : 'Чаты идут от аккаунта по умолчанию; у каждого чата его можно сменить.'

  return (
    <Frame id="accounts" title={heading} onClose={onClose} onBack={editor || deleting || job ? back : undefined}>
      <div>
        {sub && <p className="mb-4 text-[13px] leading-relaxed text-muted">{sub}</p>}
        <div>
          {error && <div role="alert" className={errorBox}>{error}</div>}
          {editor ? (
            <form onSubmit={save} className="space-y-5">
              <label className={fieldLabel}>
                <span>Название</span>
                <input autoFocus maxLength={120} required value={name} onChange={(e) => setName(e.target.value)} className={input} placeholder="Например, Рабочий" />
              </label>
              <div className="flex flex-wrap justify-end gap-2">
                <button type="button" disabled={busy} onClick={back} className={ghost}>Отмена</button>
                <button disabled={busy || !name.trim()} className={primary}>{editor.id ? 'Сохранить' : 'Начать вход'}</button>
              </div>
            </form>
          ) : deleting ? (
            <div className="space-y-5">
              <p className="text-sm leading-relaxed">Удалить «{deleting.name}»? Чаты перейдут на аккаунт {ENGINE_NAME[deleting.engine]} по умолчанию.</p>
              <div className="flex flex-wrap justify-end gap-2">
                <button type="button" disabled={busy} onClick={back} className={ghost}>Отмена</button>
                <button type="button" disabled={busy} className={`${button} border-bad/40 text-bad hover:bg-bad/10`} onClick={() => { void action(async () => {
                  applyAccounts(await api<AccountsState>(`/api/accounts/${deleting.id}`, { method: 'DELETE' }))
                  back()
                }) }}><Trash2 size={14} /> Удалить аккаунт</button>
              </div>
            </div>
          ) : job ? (
            <div className="space-y-4">
              <p role="status" className={`flex items-center gap-2 text-sm ${job.state === 'error' ? 'text-bad' : 'text-muted'}`}>
                {waiting && <span aria-hidden="true" className="h-1.5 w-1.5 shrink-0 animate-pulse rounded-full bg-warn" />}
                {job.message || (job.state === 'starting' ? 'Запускаем вход…' : 'Ожидаем подтверждения входа…')}
              </p>
              {job.url && <a href={job.url} target="_blank" rel="noopener noreferrer" className={primary}>Открыть страницу входа <ExternalLink size={14} /></a>}
              {job.code && <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-line bg-bg px-3 py-2">
                <code className="font-mono text-base tracking-[0.12em]">{job.code}</code>
                <button className={ghost} onClick={() => {
                  navigator.clipboard?.writeText(job.code!).then(() => toast('Код скопирован')).catch(() => toast('Выделите и скопируйте код'))
                }}><Clipboard size={14} /> Копировать</button>
              </div>}
              {job.needsCode && <form onSubmit={sendCode} className="flex flex-wrap items-end gap-2">
                <label className={`${fieldLabel} min-w-44 flex-1`}>
                  <span>Код со страницы входа (если запрошен)</span>
                  <input value={code} onChange={(e) => setCode(e.target.value)} className={input} autoComplete="off" />
                </label>
                <button className={`${button} h-10`} disabled={!code.trim() || busy}>Отправить код</button>
              </form>}
              <div className="flex flex-wrap justify-end gap-2 pt-1">
                {waiting && <button disabled={busy} className={ghost} onClick={() => { void action(async () => {
                  saveAccountLogin(await api<AccountLogin>(`/api/accounts/${job.id}/login`, { method: 'DELETE' }))
                }) }}>Отменить вход</button>}
                <button onClick={back} className={button} disabled={busy}>{waiting ? 'Свернуть' : 'К аккаунтам'}</button>
              </div>
            </div>
          ) : (
            <div className="space-y-6">
              {ENGINES.map((engine) => {
                const list = accounts.filter((a) => a.engine === engine)
                return (
                  <section key={engine}>
                    <div className="mb-2 flex items-center justify-between gap-2">
                      <h3 className="flex items-baseline gap-2 pl-1 text-[13px] font-medium">{ENGINE_NAME[engine]} <span className="meta">{list.length}</span></h3>
                      <button onClick={() => edit(engine)} disabled={busy} className={ghost} title={`Добавить аккаунт ${ENGINE_NAME[engine]}`}><Plus size={15} /> Добавить</button>
                    </div>
                    {list.length ? <div className={listBox}>
                      {list.map((a) => {
                        const pending = isWaiting(logins[a.id])
                        const [text, tone] = pending ? ['Ожидается вход', 'text-warn'] : STATUS[a.status]
                        return (
                          <ListRow key={a.id}
                            avatar={<AccountAvatar name={a.name} size={32} />}
                            name={a.name}
                            badge={a.isDefault && <DefaultBadge />}
                            meta={<><StatusDot tone={tone} /><span className={`shrink-0 ${tone === 'text-muted' ? '' : tone}`}>{text}</span>
                              {a.email && <span className="min-w-0 truncate text-faint">· {a.email}</span>}</>}
                            actions={<>
                              {!a.isDefault && a.status === 'ok' && !pending && <button className={ghost} disabled={busy} title="Сделать аккаунтом по умолчанию"
                                onClick={() => { void action(() => setDefaultAccount(engine, a.id)) }}><Check size={14} /><span className="max-md:hidden">Основной</span></button>}
                              {pending ? (
                                <button className={button} onClick={() => showLogin(a.id)}>Продолжить</button>
                              ) : a.kind !== 'token' && (
                                <button className={iconButton} disabled={busy} title="Войти заново" aria-label="Войти заново"
                                  onClick={() => { void action(() => startLogin(`/api/accounts/${a.id}/relogin`)) }}><RotateCw size={15} /></button>
                              )}
                              <button className={iconButton} disabled={busy} title="Переименовать" aria-label="Переименовать" onClick={() => edit(engine, a)}><Pencil size={15} /></button>
                              <button className={dangerIcon} disabled={busy} title="Удалить" aria-label="Удалить" onClick={() => { setDeleteId(a.id); setError('') }}><Trash2 size={15} /></button>
                            </>}
                          >
                            <AccountUsage account={a} />
                          </ListRow>
                        )
                      })}
                    </div> : <div className="rounded-2xl border border-dashed border-line px-4 py-5 text-center text-sm text-faint">Нет аккаунтов</div>}
                  </section>
                )
              })}
            </div>
          )}
        </div>
      </div>
    </Frame>
  )
}
