import { Bot, ExternalLink, Globe, KeyRound, PanelRight, Settings2 } from '../lib/icons'
import { useState, type FormEvent, type ReactNode } from 'react'
import { addonTool, removeAddon, saveAddonSettings, useAddons, type ServerAddon } from '../lib/addons'
import { closeWindow } from '../lib/windows'
import { toast, toggleTool, useStore } from '../store'
import { AddonIcon } from './AddonIcon'
import { Window, WindowBody } from './Window'

const INPUT = 'w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm text-fg outline-none placeholder:text-faint focus:border-faint'
const BUTTON = 'rounded-lg border border-line px-3 py-1.5 text-sm text-fg hover:bg-surface2 disabled:opacity-50'
const PRIMARY = 'rounded-lg bg-accent px-3 py-1.5 text-sm font-medium text-on-accent hover:bg-accent-hi disabled:opacity-50'

const host = (url: string) => { try { return new URL(url).host } catch { return url } }

/** Что аддону разрешено — показывается перед установкой и в настройках. */
export function AddonPermissions({ manifest }: { manifest: ServerAddon['manifest'] }) {
  const rows = [
    manifest.panel && { icon: <PanelRight size={15} />, text: `Панель «${manifest.panel.title}» в колонке инструментов. Код панели работает в изолированной песочнице без доступа к Omnex, cookie и сети.` },
    ...manifest.network.map((n) => ({
      icon: <Globe size={15} />,
      text: `Запросы к ${host(n.origin)} через сервер Omnex${Object.keys(n.headers).length ? ' — с вашими ключами, сам аддон их не видит' : ''}.`,
    })),
    ...manifest.mcp.map((m) => ({ icon: <Bot size={15} />, text: `MCP «${m.name}» для агентов Claude и Codex (${host(m.url)}).` })),
    manifest.settings.some((s) => s.secret) && { icon: <KeyRound size={15} />, text: 'Ключи хранятся на ПК с Omnex и не передаются в браузер.' },
  ].filter(Boolean) as { icon: ReactNode; text: string }[]
  return <ul className="space-y-2">
    {rows.map((row, i) => <li key={i} className="flex gap-2.5 text-sm text-muted"><span className="mt-0.5 shrink-0 text-fg">{row.icon}</span><span>{row.text}</span></li>)}
  </ul>
}

function Form({ addon }: { addon: ServerAddon }) {
  const { manifest, settings } = addon
  const [values, setValues] = useState<Record<string, string>>(() => ({ ...settings.values }))
  const [replace, setReplace] = useState<Record<string, boolean>>({})
  const [mcp, setMcp] = useState(settings.mcp)
  const [busy, setBusy] = useState(false)
  const activeTool = useStore((s) => s.activeTool)

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    const changes: Record<string, string | null> = {}
    for (const s of manifest.settings) {
      const value = (values[s.key] || '').trim()
      if (s.secret) {
        if (value) changes[s.key] = value
      } else if (value !== (settings.values[s.key] || '')) changes[s.key] = value || null
    }
    setBusy(true)
    try {
      const saved = await saveAddonSettings(addon.repo, changes, manifest.mcp.length ? mcp : undefined)
      setValues({ ...saved.settings.values })
      setReplace({})
      if (saved.settings.configured) {
        toast(`${manifest.name}: настройки сохранены`)
        closeWindow('addon-settings')
        if (manifest.panel && activeTool !== addonTool(addon.repo)) toggleTool(addonTool(addon.repo))
      } else toast('Заполните обязательные поля')
    } catch (e) {
      toast((e as Error).message)
    } finally { setBusy(false) }
  }
  const clearSecret = async (key: string) => {
    setBusy(true)
    try { await saveAddonSettings(addon.repo, { [key]: null }) } catch (e) { toast((e as Error).message) } finally { setBusy(false) }
  }
  const remove = async () => {
    if (!confirm(`Удалить аддон «${manifest.name}» и его ключи с этого ПК?`)) return
    try { await removeAddon(addon.repo); toast('Аддон удалён') } catch (e) { toast((e as Error).message) }
  }

  return <form onSubmit={submit} className="space-y-5">
    <div className="flex items-start gap-3">
      <span className="flex size-10 shrink-0 items-center justify-center rounded-xl border border-line bg-surface text-fg"><AddonIcon addon={addon} size={20} /></span>
      <div className="min-w-0">
        <h3 className="font-semibold">{manifest.name} <span className="meta font-normal">v{manifest.version}</span></h3>
        <p className="text-sm text-muted">{manifest.description}</p>
      </div>
    </div>
    {manifest.settings.map((s) => {
      const saved = s.secret && addon.settings.secrets[s.key]
      const id = `addon-setting-${s.key}`
      return <div key={s.key} className="space-y-1.5">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <label htmlFor={id} className="text-sm font-medium">{s.label}{s.required && <span className="text-bad"> *</span>}</label>
          {s.link && <a href={s.link} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-xs text-muted hover:text-fg hover:underline">
            {s.secret ? 'Получить ключ' : 'Подробнее'} <ExternalLink size={12} />
          </a>}
        </div>
        {saved && !replace[s.key] ? (
          <div className="flex items-center gap-2">
            <span className="flex-1 rounded-lg border border-line bg-surface px-3 py-2 text-sm text-muted">Сохранён на ПК · ••••••••</span>
            <button type="button" className={BUTTON} onClick={() => setReplace({ ...replace, [s.key]: true })}>Заменить</button>
            {!s.required && <button type="button" className={`${BUTTON} text-bad`} disabled={busy} onClick={() => void clearSecret(s.key)}>Стереть</button>}
          </div>
        ) : (
          <input id={id} className={INPUT} type={s.secret ? 'password' : 'text'} autoComplete="off" spellCheck={false}
            placeholder={s.placeholder} value={values[s.key] || ''} autoFocus={s.secret && !saved && s === manifest.settings.find((x) => x.secret)}
            onChange={(e) => setValues({ ...values, [s.key]: e.target.value })} />
        )}
        {s.help && <p className="text-xs text-muted">{s.help}</p>}
      </div>
    })}
    {manifest.mcp.length > 0 && <label className="flex cursor-pointer items-start gap-2.5 rounded-lg border border-line p-3 text-sm">
      <input type="checkbox" className="mt-0.5" checked={mcp} onChange={(e) => setMcp(e.target.checked)} />
      <span><span className="font-medium">Инструменты для агентов (MCP)</span>
        <span className="block text-xs text-muted">Claude и Codex смогут читать и менять данные {manifest.name} в чатах. Включается со следующего сообщения агенту.</span></span>
    </label>}
    <details className="rounded-lg border border-line px-3 py-2">
      <summary className="cursor-pointer text-sm">Разрешения аддона</summary>
      <div className="mt-2"><AddonPermissions manifest={manifest} /></div>
    </details>
    <div className="flex flex-wrap items-center gap-2">
      <button type="submit" className={PRIMARY} disabled={busy}>{busy ? 'Сохраняем…' : 'Сохранить'}</button>
      <button type="button" className={BUTTON} onClick={() => closeWindow('addon-settings')}>Отмена</button>
      <button type="button" className={`${BUTTON} ml-auto text-bad`} onClick={() => void remove()}>Удалить аддон</button>
    </div>
  </form>
}

export function AddonSettings() {
  const repo = useAddons((s) => s.settingsFor)
  const addon = useAddons((s) => s.list.find((a) => repo && a.repo.toLowerCase() === repo.toLowerCase()))
  return <Window id="addon-settings" title={addon ? `Настройки · ${addon.manifest.name}` : 'Настройки аддона'} icon={<Settings2 size={17} />}
    size={{ w: 520, h: 560 }} onClose={() => closeWindow('addon-settings')}>
    <WindowBody className="pt-4">
      {addon ? <Form key={addon.repo + addon.commit} addon={addon} /> : <p className="text-sm text-muted">Аддон не найден. Возможно, его удалили.</p>}
    </WindowBody>
  </Window>
}
