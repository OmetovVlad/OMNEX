import { Check, EyeOff, Pencil, Plus, RotateCw, Trash2 } from '../lib/icons'
import { useMemo, useState, type FormEvent } from 'react'
import { api } from '../api'
import { applyAccounts, setDefaultAccount, toast, useStore } from '../store'
import type { AccountInfo, AccountsState } from '../types'
import { dangerIcon, DefaultBadge, errorBox, fieldLabel, Frame, ghost, iconButton, input, listBox, ListRow, primary, StatusDot } from './Accounts'
import { AccountAvatar } from './AccountAvatar'
import { plural } from '../lib/format'

const STATUS: Record<AccountInfo['status'], [string, string]> = {
  ok: ['Ключ работает', 'text-ok'],
  logged_out: ['Не проверен', 'text-muted'],
  expired: ['Ключ отклонён', 'text-warn'],
  error: ['Провайдер недоступен', 'text-bad'],
}

/** Готовые адреса: заполняют название и адрес API, ключ вводится вручную. */
const PRESETS = [
  { name: 'Tooken Club', url: 'https://tooken.club/v1' },
  { name: 'OpenRouter', url: 'https://openrouter.ai/api/v1' },
  { name: 'OpenAI', url: 'https://api.openai.com/v1' },
  { name: 'DeepSeek', url: 'https://api.deepseek.com/v1' },
]

type Editor = { mode: 'add' } | { mode: 'rename'; account: AccountInfo } | null

/**
 * API-провайдеры — отдельный агент чата наравне с Claude и Codex.
 * Модели провайдера видны только когда в чате выбран этот провайдер.
 */
export function Providers({ onClose }: { onClose: () => void }) {
  const allAccounts = useStore((s) => s.accounts)
  const providers = useMemo(() => allAccounts.filter((a) => a.engine === 'api'), [allAccounts])
  const [editor, setEditor] = useState<Editor>(null)
  const [name, setName] = useState('')
  const [baseUrl, setBaseUrl] = useState('')
  const [token, setToken] = useState('')
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState('')
  const [expanded, setExpanded] = useState<string | null>(null)
  const [modelId, setModelId] = useState('')

  const run = async (key: string, action: () => Promise<void>) => {
    setBusy(key)
    setError('')
    try {
      await action()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(null)
    }
  }
  const openAdd = () => { setEditor({ mode: 'add' }); setName(''); setBaseUrl(''); setToken(''); setError('') }
  const openRename = (account: AccountInfo) => { setEditor({ mode: 'rename', account }); setName(account.name); setError('') }

  const save = (e: FormEvent) => {
    e.preventDefault()
    if (!editor) return
    void run('save', async () => {
      if (editor.mode === 'add') {
        applyAccounts(await api<AccountsState>('/api/accounts/api', { method: 'POST', json: { name, base_url: baseUrl, token } }))
        toast(`Провайдер «${name.trim()}» добавлен`)
      } else {
        applyAccounts(await api<AccountsState>(`/api/accounts/${editor.account.id}`, { method: 'PATCH', json: { name } }))
      }
      setToken('')
      setEditor(null)
    })
  }
  const refresh = (account: AccountInfo) => run(account.id, async () => {
    applyAccounts(await api<AccountsState>(`/api/accounts/${account.id}/models`, { method: 'POST' }))
    toast('Список моделей обновлён')
  })
  const setManualModel = (account: AccountInfo, id: string, enabled: boolean) => run('manual-model', async () => {
    applyAccounts(await api<AccountsState>(`/api/accounts/${account.id}/models/manual`, {
      method: 'PUT',
      json: { model_id: id, enabled },
    }))
    if (enabled) setModelId('')
    toast(enabled ? 'Модель добавлена' : 'Модель убрана из добавленных вручную')
  })
  const toggleManualOnly = (account: AccountInfo) => run('manual-only', async () => {
    const enabled = !(account.only_manual_models ?? false)
    applyAccounts(await api<AccountsState>(`/api/accounts/${account.id}/models/manual-only`, {
      method: 'PUT',
      json: { enabled },
    }))
    toast(enabled ? 'Показываю только добавленные вручную' : 'Показываю все модели')
  })
  const remove = (account: AccountInfo) => {
    if (!window.confirm(`Удалить API-провайдер «${account.name}»? Чаты останутся, но этот агент в них станет недоступен.`)) return
    void run(account.id, async () => {
      applyAccounts(await api<AccountsState>(`/api/accounts/${account.id}`, { method: 'DELETE' }))
      toast('API-провайдер удалён')
    })
  }

  const title = editor?.mode === 'add' ? 'Новый API-провайдер' : editor ? 'Переименовать провайдер' : 'API-провайдеры'
  const host = (url?: string | null) => { try { return url ? new URL(url).host : '' } catch { return url || '' } }

  return (
    <Frame id="providers" title={title} onClose={onClose} onBack={editor ? () => { setEditor(null); setError('') } : undefined}>
      <div>
        {!editor && <p className="mb-4 text-[13px] leading-relaxed text-muted">Сервисы с OpenAI- или Anthropic-совместимым API. В чате провайдер выбирается как отдельный агент рядом с Claude и Codex.</p>}
        <div>
          {error && <div role="alert" className={errorBox}>{error}</div>}

          {editor ? (
            <form onSubmit={save} className="space-y-5">
              {editor.mode === 'add' && (
                <div className="space-y-2">
                  <div className="text-[13px] text-muted">Готовые адреса</div>
                  <div className="flex flex-wrap gap-1.5">
                    {PRESETS.map((p) => (
                      <button key={p.name} type="button" onClick={() => { setName(p.name); setBaseUrl(p.url) }} aria-pressed={baseUrl === p.url}
                        className={`h-8 rounded-full border px-3 text-[13px] ${baseUrl === p.url ? 'border-muted bg-surface2 text-fg' : 'border-line text-muted hover:bg-surface2 hover:text-fg'}`}>
                        {p.name}
                      </button>
                    ))}
                  </div>
                </div>
              )}
              <label className={fieldLabel}>
                <span>Название</span>
                <input autoFocus maxLength={120} required value={name} onChange={(e) => setName(e.target.value)} className={input} placeholder="Например, Tooken Club" />
              </label>
              {editor.mode === 'add' && <>
                <label className={fieldLabel}>
                  <span>Адрес API</span>
                  <input required value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} className={`${input} font-mono text-[13px]`} placeholder="https://api.example.com/v1" inputMode="url" />
                  <span className="block text-xs text-faint">Без /v1 в конце адрес тоже подойдёт — версия добавится сама.</span>
                </label>
                <label className={fieldLabel}>
                  <span>API-ключ</span>
                  <input required type="password" value={token} onChange={(e) => setToken(e.target.value)} className={`${input} font-mono`} autoComplete="off" />
                  <span className="block text-xs text-faint">При сохранении ключ проверяется запросом списка моделей.</span>
                </label>
              </>}
              <div className="flex flex-wrap justify-end gap-2">
                <button type="button" disabled={!!busy} onClick={() => { setEditor(null); setError('') }} className={ghost}>Отмена</button>
                <button disabled={!!busy || !name.trim() || (editor.mode === 'add' && (!baseUrl.trim() || !token.trim()))} className={primary}>
                  {busy === 'save' ? (editor.mode === 'add' ? 'Проверяю ключ…' : 'Сохраняю…') : editor.mode === 'add' ? 'Добавить' : 'Сохранить'}
                </button>
              </div>
            </form>
          ) : (
            <div className="space-y-5">
              <section>
                <div className="mb-2 flex items-center justify-between gap-2">
                  <h3 className="flex items-baseline gap-2 pl-1 text-[13px] font-medium">Подключённые <span className="meta">{providers.length}</span></h3>
                  <button className={ghost} disabled={!!busy} onClick={openAdd}><Plus size={15} /> Добавить</button>
                </div>
                {providers.length ? <div className={listBox}>
                  {providers.map((a) => {
                    const models = a.models || []
                    const [text, tone] = STATUS[a.status]
                    return (
                      <ListRow key={a.id}
                        avatar={<AccountAvatar name={a.name} size={32} />}
                        name={a.name}
                        badge={a.isDefault && providers.length > 1 && <DefaultBadge />}
                        meta={<>
                          <StatusDot tone={tone} /><span className={`shrink-0 ${tone === 'text-muted' ? '' : tone}`}>{text}</span>
                          <span className="text-faint">·</span>
                          <button type="button" aria-expanded={expanded === a.id} title="Управлять моделями" disabled={!!busy}
                            className="shrink-0 hover:text-fg hover:underline" onClick={() => {
                              setExpanded(expanded === a.id ? null : a.id)
                              setModelId('')
                              setError('')
                            }}>
                            {models.length} {plural(models.length, 'модель', 'модели', 'моделей')}
                          </button>
                          <span className="min-w-0 truncate font-mono text-[11px] text-faint" title={a.base_url || undefined}>· {host(a.base_url)}</span>
                        </>}
                        actions={<>
                          {!a.isDefault && providers.length > 1 && (
                            <button className={ghost} disabled={!!busy} title="Сделать провайдером по умолчанию" onClick={() => { void run(a.id, () => setDefaultAccount('api', a.id)) }}>
                              <Check size={14} /><span className="max-md:hidden">Основной</span>
                            </button>
                          )}
                          <button className={iconButton} disabled={!!busy} title="Обновить список моделей" aria-label="Обновить модели" onClick={() => { void refresh(a) }}>
                            <RotateCw size={15} className={busy === a.id ? 'animate-spin' : ''} />
                          </button>
                          <button className={iconButton} disabled={!!busy} title="Переименовать" aria-label="Переименовать" onClick={() => openRename(a)}><Pencil size={15} /></button>
                          <button className={dangerIcon} disabled={!!busy} title="Удалить" aria-label="Удалить" onClick={() => remove(a)}><Trash2 size={15} /></button>
                        </>}
                      >
                        {expanded === a.id && (
                          <div className="mt-3 space-y-3 md:ml-11">
                            <form onSubmit={(e) => { e.preventDefault(); void setManualModel(a, modelId.trim(), true) }} className="space-y-1.5">
                              <label htmlFor={`model-id-${a.id}`} className={fieldLabel}>ID модели</label>
                              <div className="flex flex-wrap items-center gap-2">
                                <input id={`model-id-${a.id}`} value={modelId} onChange={(e) => setModelId(e.target.value)}
                                  required maxLength={256} placeholder="Например, openrouter/auto"
                                  autoComplete="off" autoCapitalize="none" spellCheck={false} disabled={!!busy}
                                  className={`${input} min-w-32 flex-1 font-mono`} />
                                <button className={primary} disabled={!!busy || !modelId.trim()}><Plus size={14} /> Добавить по ID</button>
                              </div>
                              <p className="text-xs text-faint">Укажите точный ID из документации провайдера. Доступность проверится при первом запросе к модели.</p>
                            </form>
                            {models.length > 0 && (
                              <div className="space-y-2">
                                <button type="button" onClick={() => toggleManualOnly(a)}
                                  className={`flex items-center gap-2 rounded-full border px-2 py-1 text-xs ${a.only_manual_models ? 'bg-surface2 text-fg border-accent' : 'border-line text-muted hover:bg-surface2 hover:text-fg'}`}>
                                  <EyeOff size={12} className={a.only_manual_models ? 'text-accent' : 'text-muted'} />
                                  <span>{a.only_manual_models ? 'Все модели' : 'Только вручную'}</span>
                                </button>
                                <div className="max-h-48 overflow-y-auto rounded-xl border border-line bg-surface px-3 py-2 text-xs">
                                  {((a.only_manual_models ?? false) ? models.filter((m) => m.manual) : models).map((m) => (
                                    <div key={m.value} className="flex min-h-7 items-center gap-2">
                                      <div className="min-w-0 flex-1" title={m.value}>
                                        <div className="truncate">{m.displayName}</div>
                                        {m.displayName !== m.value && <div className="meta truncate">{m.value}</div>}
                                      </div>
                                      {m.manual && <>
                                        <span className="text-faint">Вручную</span>
                                        <button type="button" className={dangerIcon} disabled={!!busy}
                                          aria-label={`Убрать вручную добавленную модель ${m.value}`}
                                          onClick={() => { void setManualModel(a, m.value, false) }}><Trash2 size={13} /></button>
                                      </>}
                                    </div>
                                  ))}
                                  {(a.only_manual_models ?? false) && !models.some((m) => m.manual) && <div className="text-faint">Нет моделей, добавленных вручную</div>}
                                </div>
                              </div>
                            )}
                          </div>
                        )}
                      </ListRow>
                    )
                  })}
                </div> : <div className="flex flex-col items-center gap-3 rounded-2xl border border-dashed border-line px-4 py-7 text-center">
                  <span className="text-sm text-faint">Провайдеры ещё не добавлены</span>
                  <button className={primary} disabled={!!busy} onClick={openAdd}><Plus size={15} /> Добавить провайдер</button>
                </div>}
              </section>
              <p className="px-1 text-xs leading-relaxed text-faint">
                Модели работают с папкой проекта через инструменты по разрешениям чата. Введите / в чате, чтобы выбрать локальный скилл Codex или Claude. Инструкции выбранного скилла отправляются провайдеру вместе с запросом.
              </p>
            </div>
          )}
        </div>
      </div>
    </Frame>
  )
}
