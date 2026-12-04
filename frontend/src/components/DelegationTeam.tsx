import { Plus, Send, UsersRound, X } from '../lib/icons'
import { Window } from './Window'
import { useEffect, useId, useState } from 'react'
import { api } from '../api'
import { baseName } from '../lib/format'
import { useStore } from '../store'
import type { ModelInfo } from '../types'

type Profile = { name: string; account: string; model: string; access: 'read_only' | 'worktree' }
type Team = { workers: Profile[] }

const sizes = new Map<string, number>()
const CHANGED = 'delegation-team-changed'

/** Сколько исполнителей настроено для папки проекта; обновляется после сохранения. */
export function useTeamSize(cwd: string | null) {
  const [size, setSize] = useState<number | null>(null)
  useEffect(() => {
    if (!cwd) return
    let live = true
    const load = () => api<Team>(`/api/delegation/team?cwd=${encodeURIComponent(cwd)}`)
      .then(({ workers }) => { sizes.set(cwd, workers.length); if (live) setSize(workers.length) })
      .catch(() => { if (live) setSize(null) })
    if (sizes.has(cwd)) setSize(sizes.get(cwd)!)
    load()
    const changed = (e: Event) => { if ((e as CustomEvent<string>).detail === cwd) load() }
    window.addEventListener(CHANGED, changed)
    return () => { live = false; window.removeEventListener(CHANGED, changed) }
  }, [cwd])
  return cwd ? size : null
}

/** Окно настройки исполнителей проекта (открывается из поля ввода чата). */
export function DelegationDialog({ cwd, onClose, onInsert }: { cwd: string; onClose: () => void; onInsert?: (text: string) => void }) {
  return (
    <Window id="team" title="Исполнители проекта" subtitle={baseName(cwd)} icon={<UsersRound size={16} />}
      size={{ w: 760, h: 560 }} min={{ w: 440, h: 300 }} onClose={onClose}>
      <div className="min-h-0 flex-1 overflow-y-auto p-3 max-md:pb-safe" title={undefined}>
        <DelegationTeam cwd={cwd} bare onInsert={onInsert && ((text) => { onInsert(text); onClose() })} />
      </div>
    </Window>
  )
}

export function DelegationTeam({ cwd, onInsert, bare = false }: { cwd: string; onInsert?: (text: string) => void; bare?: boolean }) {
  const accounts = useStore((s) => s.accounts)
  const meta = useStore((s) => s.meta)
  const eligible = accounts.filter((account) => account.engine !== 'api')
  const ready = eligible.filter((account) => account.status === 'ok')
  const path = `/api/delegation/team?cwd=${encodeURIComponent(cwd)}`
  const id = useId()
  const [profiles, setProfiles] = useState<Profile[] | null>(null)
  const [saved, setSaved] = useState<Profile[]>([])
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const [accountModels, setAccountModels] = useState<Record<string, ModelInfo[]>>({})
  const changed = JSON.stringify(profiles) !== JSON.stringify(saved)
  const accountIds = [...new Set(profiles?.map((row) => row.account))].sort().join(',')

  useEffect(() => {
    const controller = new AbortController()
    api<Team>(path, { signal: controller.signal }).then(({ workers }) => {
      setProfiles(workers)
      setSaved(workers)
    }).catch((e) => { if (!controller.signal.aborted) setError(e.message) })
    return () => controller.abort()
  }, [path])

  useEffect(() => {
    if (!accountIds) return
    const controller = new AbortController()
    for (const account of accountIds.split(',')) {
      api<ModelInfo[]>(`/api/delegation/models?account=${encodeURIComponent(account)}`, { signal: controller.signal })
        .then((models) => setAccountModels((previous) => ({ ...previous, [account]: models })))
        .catch(() => {})
    }
    return () => controller.abort()
  }, [accountIds])

  const update = (index: number, patch: Partial<Profile>) => {
    setProfiles((all) => all?.map((row, i) => i === index ? { ...row, ...patch } : row) ?? null)
  }

  const save = async () => {
    if (!profiles) return
    setSaving(true)
    setError('')
    try {
      const { workers } = await api<Team>(path, {
        method: 'PUT',
        json: { workers: profiles.map((profile) => ({ ...profile, name: profile.name.trim(), model: profile.model.trim() })) },
      })
      setProfiles(workers)
      setSaved(workers)
      window.dispatchEvent(new CustomEvent(CHANGED, { detail: cwd }))
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setSaving(false)
    }
  }

  return (
    <section className={bare ? '' : 'mb-2 rounded-xl border border-line/70 p-3'}>
      {!bare && <h3 className="text-[13px] font-medium text-fg">Исполнители проекта</h3>}
      <p className={`${bare ? '' : 'mt-1 '}text-xs text-muted`}>
        Ведущий агент чата (Claude или Codex) может поручить исполнителю исследование или правки в отдельной копии Git.
        Попросите в чате, например: «поручи исполнителю Sonnet проверить тесты».
      </p>
      {error && <p role="alert" className="mt-2 text-xs text-bad">{error}</p>}
      {!profiles && !error && <p className="mt-2 text-xs text-faint">Загрузка исполнителей…</p>}
      {profiles && (
        <>
          {profiles.map((profile, index) => {
            const account = eligible.find((a) => a.id === profile.account)
            const models = accountModels[profile.account] ?? (account?.engine === 'claude' ? meta?.models : undefined)
            const field = `${id}-${index}`
            return (
              <div key={index} className="mt-3 grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto] items-end gap-2 text-xs sm:grid-cols-[repeat(4,minmax(0,1fr))_auto]">
                <div className="min-w-0 text-muted">
                  <label htmlFor={`${field}-name`}>Имя</label>
                  <input id={`${field}-name`} value={profile.name} maxLength={60} disabled={saving} onChange={(e) => update(index, { name: e.target.value })}
                    className="mt-1 block w-full min-w-0 rounded-md border border-line bg-surface2 px-2 py-1.5 text-fg" placeholder="Исполнитель" />
                </div>
                <div className="min-w-0 text-muted">
                  <label htmlFor={`${field}-account`}>Аккаунт</label>
                  <select id={`${field}-account`} value={profile.account} disabled={saving} onChange={(e) => update(index, { account: e.target.value, model: '' })}
                    className="mt-1 block w-full min-w-0 rounded-md border border-line bg-surface2 px-2 py-1.5 text-fg">
                    {!account && <option value={profile.account}>Аккаунт удалён</option>}
                    {eligible.map((a) => <option key={a.id} value={a.id} disabled={a.status !== 'ok' && a.id !== profile.account}>
                      {a.engine === 'codex' ? 'Codex' : 'Claude'} · {a.name}{a.status === 'ok' ? '' : ' (нужен вход)'}
                    </option>)}
                  </select>
                </div>
                <div className="col-start-1 min-w-0 text-muted sm:col-start-auto">
                  <label htmlFor={`${field}-model`}>Модель</label>
                  <input id={`${field}-model`} value={profile.model} list={`${field}-models`} maxLength={120} disabled={saving} onChange={(e) => update(index, { model: e.target.value })}
                    className="mt-1 block w-full min-w-0 rounded-md border border-line bg-surface2 px-2 py-1.5 font-mono text-fg"
                    placeholder={account?.engine === 'codex' ? 'ID модели' : 'sonnet'} />
                  <datalist id={`${field}-models`}>
                    {models?.filter((model) => model.value !== 'default').map((model) => <option key={model.value} value={model.value}>{model.displayName}</option>)}
                  </datalist>
                </div>
                <div className="min-w-0 text-muted">
                  <label htmlFor={`${field}-access`}>Доступ</label>
                  <select id={`${field}-access`} value={profile.access} disabled={saving} onChange={(e) => update(index, { access: e.target.value as Profile['access'] })}
                    className="mt-1 block w-full min-w-0 rounded-md border border-line bg-surface2 px-2 py-1.5 text-fg">
                    <option value="read_only">Чтение</option>
                    <option value="worktree">Правки в копии Git</option>
                  </select>
                </div>
                <button type="button" disabled={saving} aria-label={`Удалить ${profile.name || 'исполнителя'}`}
                  onClick={() => setProfiles(profiles.filter((_, i) => i !== index))}
                  className="rounded-md p-1.5 text-faint hover:bg-surface2 hover:text-bad"><X size={15} /></button>
              </div>
            )
          })}
          <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
            {ready.length > 0 && profiles.length < 8 && (
              <button type="button" disabled={saving} onClick={() => setProfiles([...profiles, { name: '', account: ready[0].id, model: '', access: 'read_only' }])}
                className="inline-flex items-center gap-1 rounded-md px-2 py-1.5 text-muted hover:bg-surface2 hover:text-fg"><Plus size={14} /> Добавить</button>
            )}
            {changed && (
              <button type="button" onClick={save} disabled={saving || profiles.some((p) => !p.name.trim() || !p.model.trim() || !eligible.some((a) => a.id === p.account))}
                className="rounded-md bg-accent px-2.5 py-1.5 font-medium text-on-accent hover:bg-accent-hi disabled:opacity-50">
                {saving ? 'Сохраняю…' : 'Сохранить'}
              </button>
            )}
            {!changed && saved.length > 0 && onInsert && (
              <button type="button" onClick={() => onInsert('Подключи исполнителя из настроек проекта. Поручение — ')}
                className="inline-flex items-center gap-1 rounded-md px-2 py-1.5 text-muted hover:bg-surface2 hover:text-fg"><Send size={13} /> Дать поручение</button>
            )}
          </div>
          {profiles.length === 0 && ready.length > 0 && <p className="mt-2 text-xs text-faint">Пока никого нет. Нажмите «Добавить» и выберите аккаунт и более дешёвую модель.</p>}
          {ready.length === 0 && <p className="mt-1 text-xs text-faint">Войдите в аккаунт Claude или Codex, чтобы добавить исполнителя.</p>}
        </>
      )}
    </section>
  )
}
