import { useEffect, useRef, useState } from 'react'
import { ExternalLink, Loader2, Plus, Search, Trash2 } from '../lib/icons'
import { api } from '../api'
import { invalidateCaps, toast } from '../store'

type Variable = { name?: string; value?: string; default?: string; description?: string; isRequired?: boolean; isSecret?: boolean; type?: string; variables?: Record<string, Variable> }
type Package = { registryType: string; identifier: string; version?: string; transport?: { type: string }; environmentVariables?: Variable[]; packageArguments?: Variable[]; runtimeArguments?: Variable[] }
type Remote = { type: string; url: string; headers?: Variable[] }
type Server = { name: string; title?: string; description: string; version: string; repository?: { url: string }; packages?: Package[]; remotes?: Remote[] }
type Recipe = { label: string; transport: 'http' | 'stdio'; url: string; command: string; args: string[]; env: Record<string, string>; headers: Record<string, string> }
type Installed = { name: string; transport: string; enabled: boolean }
const input = 'w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm outline-none focus:border-faint'
const button = 'rounded-lg border border-line px-3 py-2 text-xs hover:bg-surface2 disabled:opacity-40'

function variables(list: Variable[] = []) {
  return Object.fromEntries(list.filter((v) => v.name).map((v) => [v.name!, v.value != null || v.default != null ? resolveValue(v) : (v.isRequired ? '<заполните>' : '')]))
}

function resolveValue(v: Variable) {
  let value = v.value ?? v.default ?? '<заполните>'
  for (const [name, variable] of Object.entries(v.variables || {})) {
    value = value.replaceAll(`{${name}}`, variable.default ?? '<заполните>')
  }
  return value
}

function argumentsFor(list: Variable[] = []) {
  return list.flatMap((v) => {
    if (!v.isRequired && v.value == null && v.default == null) return []
    const value = resolveValue(v)
    return v.type === 'named' && v.name ? [v.name, value] : [value]
  })
}

function recipes(server: Server): Recipe[] {
  const remote = (server.remotes || []).filter((r) => r.type === 'streamable-http').map((r) => ({
    label: `HTTP · ${r.url}`, transport: 'http' as const, url: r.url, command: '', args: [], env: {}, headers: variables(r.headers),
  }))
  const local = (server.packages || []).filter((p) => ['npm', 'pypi'].includes(p.registryType) && p.transport?.type === 'stdio').map((p) => {
    const npm = p.registryType === 'npm'
    const pkg = p.identifier + (p.version ? `${npm ? '@' : '=='}${p.version}` : '')
    return { label: `${p.registryType} · ${pkg}`, transport: 'stdio' as const, url: '', command: npm ? 'npx' : 'uvx',
      args: [...(npm ? ['-y'] : []), ...argumentsFor(p.runtimeArguments), pkg, ...argumentsFor(p.packageArguments)], env: variables(p.environmentVariables), headers: {} }
  })
  return [...remote, ...local]
}

function Editor({ server, onClose, onSaved }: { server: Server | null; onClose: () => void; onSaved: () => void }) {
  const options = server ? recipes(server) : []
  const empty: Recipe = { label: '', transport: 'http', url: '', command: '', args: [], env: {}, headers: {} }
  const [recipe, setRecipe] = useState(options[0] || empty)
  const [name, setName] = useState(server?.name.replace(/[^A-Za-z0-9_-]/g, '-').slice(0, 100) || '')
  const [args, setArgs] = useState(JSON.stringify(recipe.args, null, 2))
  const [env, setEnv] = useState(JSON.stringify(recipe.env, null, 2))
  const [headers, setHeaders] = useState(JSON.stringify(recipe.headers, null, 2))
  const [tokenVar, setTokenVar] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const editorRef = useRef<HTMLDivElement>(null)
  useEffect(() => { editorRef.current?.scrollIntoView({ block: 'nearest', behavior: 'smooth' }) }, [])
  const select = (r: Recipe) => { setRecipe(r); setArgs(JSON.stringify(r.args, null, 2)); setEnv(JSON.stringify(r.env, null, 2)); setHeaders(JSON.stringify(r.headers, null, 2)) }
  const save = async () => {
    setError('')
    setBusy(true)
    try {
      const parsedArgs = recipe.transport === 'stdio' ? JSON.parse(args) : []
      const parsedEnv = recipe.transport === 'stdio' ? JSON.parse(env) : {}
      const parsedHeaders = recipe.transport === 'http' ? JSON.parse(headers) : {}
      if (!Array.isArray(parsedArgs) || parsedArgs.some((v) => typeof v !== 'string')) throw new Error('Аргументы: JSON-массив строк')
      for (const map of [parsedEnv, parsedHeaders]) {
        if (!map || Array.isArray(map) || typeof map !== 'object' || Object.values(map).some((v) => typeof v !== 'string')) throw new Error('Переменные и заголовки: JSON-объект со строковыми значениями')
      }
      const body = { name, transport: recipe.transport, url: recipe.url, command: recipe.command, args: parsedArgs, env: parsedEnv, headers: parsedHeaders, bearerTokenEnvVar: tokenVar }
      if (JSON.stringify(body).includes('<заполните>')) throw new Error('Заполните обязательные параметры')
      await api('/api/codex/mcp', { method: 'POST', json: body })
      invalidateCaps()
      toast('MCP сохранён. Codex подхватит его со следующего сообщения.')
      onSaved()
    } catch (e: any) { setError(e.message) } finally { setBusy(false) }
  }
  return <div ref={editorRef} className="space-y-3 rounded-xl border border-accent/50 p-3">
    <div className="text-sm font-medium">{server?.title || server?.name || 'Свой MCP-сервер'}</div>
    {options.length > 0 && <label className="block text-xs text-muted">Способ подключения<select className={`${input} mt-1`} disabled={busy} onChange={(e) => select(options[Number(e.target.value)])}>{options.map((r, i) => <option key={i} value={i}>{r.label}</option>)}</select></label>}
    <label className="block text-xs text-muted">Имя в Codex<input className={`${input} mt-1`} disabled={busy} value={name} onChange={(e) => setName(e.target.value)} placeholder="my-server" /></label>
    {!server && <label className="block text-xs text-muted">Транспорт<select className={`${input} mt-1`} disabled={busy} value={recipe.transport} onChange={(e) => setRecipe({ ...recipe, transport: e.target.value as Recipe['transport'] })}><option value="http">HTTP</option><option value="stdio">Локальная команда (stdio)</option></select></label>}
    {recipe.transport === 'http' ? <>
      <label className="block text-xs text-muted">URL<input className={`${input} mt-1`} disabled={busy} value={recipe.url} onChange={(e) => setRecipe({ ...recipe, url: e.target.value })} placeholder="https://example.com/mcp" /></label>
      <label className="block text-xs text-muted">HTTP-заголовки (JSON, например Authorization)<textarea className={`${input} mt-1 font-mono text-xs`} disabled={busy} rows={3} value={headers} onChange={(e) => setHeaders(e.target.value)} spellCheck={false} /></label>
      <label className="block text-xs text-muted">Переменная окружения с Bearer-токеном (необязательно)<input className={`${input} mt-1`} disabled={busy} value={tokenVar} onChange={(e) => setTokenVar(e.target.value)} placeholder="MY_API_TOKEN" /></label>
      <p className="text-xs text-faint">Переменная должна быть задана на ПК с бэкендом. Для OAuth пока нужен вход через «codex mcp login ИМЯ» в терминале рабочего ПК.</p>
    </> : <>
      <label className="block text-xs text-muted">Команда<input className={`${input} mt-1`} disabled={busy} value={recipe.command} onChange={(e) => setRecipe({ ...recipe, command: e.target.value })} placeholder="npx" /></label>
      <label className="block text-xs text-muted">Аргументы (JSON-массив)<textarea className={`${input} mt-1 font-mono text-xs`} disabled={busy} rows={4} value={args} onChange={(e) => setArgs(e.target.value)} spellCheck={false} /></label>
      <label className="block text-xs text-muted">Переменные окружения (JSON)<textarea className={`${input} mt-1 font-mono text-xs`} disabled={busy} rows={3} value={env} onChange={(e) => setEnv(e.target.value)} spellCheck={false} /></label>
      <p className="text-xs text-faint">Команда запускается на ПК с бэкендом. Для npm нужен Node.js, для PyPI — uv. Пакет загрузится при первом запуске Codex.</p>
    </>}
    <p className="text-xs text-faint">Подключение сохраняется в личную конфигурацию Codex и действует во всех проектах. Ключи сохраняются в config.toml.</p>
    {error && <div role="alert" className="text-sm text-bad">{error}</div>}
    <div className="flex gap-2"><button className="flex items-center gap-2 rounded-lg bg-accent px-3 py-2 text-xs font-medium text-on-accent disabled:opacity-40" disabled={busy} onClick={save}>{busy && <Loader2 size={13} className="animate-spin" />}Подключить</button><button className={button} disabled={busy} onClick={onClose}>Отмена</button></div>
  </div>
}

export function McpManager({ onChanged }: { onChanged: () => void }) {
  const [installed, setInstalled] = useState<Installed[]>([])
  const [servers, setServers] = useState<Server[]>([])
  const [q, setQ] = useState('')
  const [cursor, setCursor] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [listError, setListError] = useState('')
  const [reload, setReload] = useState(0)
  const [editing, setEditing] = useState<Server | 'custom' | null>(null)
  const [removing, setRemoving] = useState('')
  const searchRef = useRef(q)
  const loadInstalled = () => api<Installed[]>('/api/codex/mcp').then((data) => { setInstalled(data); setListError('') }).catch((e) => setListError(e.message))
  useEffect(() => { loadInstalled() }, [])
  useEffect(() => {
    const controller = new AbortController()
    searchRef.current = q
    if (q.trim() && q.trim().length < 3) return () => controller.abort()
    const timer = setTimeout(() => {
      setLoading(true); setError(''); setServers([]); setCursor(null)
      api<{ servers: Server[]; nextCursor: string | null }>(`/api/codex/mcp/catalog?q=${encodeURIComponent(q.trim())}`, { signal: controller.signal })
        .then((data) => { setServers(data.servers); setCursor(data.nextCursor) })
        .catch((e) => { if (!controller.signal.aborted) setError(e.message) })
        .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    }, 350)
    return () => { clearTimeout(timer); controller.abort() }
  }, [q, reload])
  const changed = () => { setEditing(null); loadInstalled(); invalidateCaps(); onChanged() }
  const remove = async (name: string) => {
    if (!confirm(`Удалить MCP «${name}» из личной конфигурации Codex?`)) return
    setRemoving(name)
    try { await api(`/api/codex/mcp/${encodeURIComponent(name)}`, { method: 'DELETE' }); changed() }
    catch (e: any) { toast(e.message) } finally { setRemoving('') }
  }
  const more = async () => {
    const query = q
    setLoading(true); setError('')
    try {
      const data = await api<{ servers: Server[]; nextCursor: string | null }>(`/api/codex/mcp/catalog?q=${encodeURIComponent(q.trim())}&cursor=${encodeURIComponent(cursor || '')}`)
      // Ignore a page if search changed while it was loading.
      if (searchRef.current !== query) return
      setServers((prev) => [...prev, ...data.servers.filter((s) => !prev.some((p) => p.name === s.name))]); setCursor(data.nextCursor)
    } catch (e: any) { if (searchRef.current === query) setError(e.message) }
    finally { if (searchRef.current === query) setLoading(false) }
  }
  return <div className="space-y-4 px-1 py-2">
    <div>
      <div className="mb-2 flex items-center justify-between"><span className="text-sm font-medium">Личные подключения</span><button className={button} onClick={() => setEditing('custom')}><Plus size={13} className="mr-1 inline" />Свой сервер</button></div>
      {listError && <div role="alert" className="text-xs text-bad">{listError} <button className="underline" onClick={loadInstalled}>Повторить</button></div>}
      {!listError && installed.length === 0 && <p className="text-xs text-faint">Подключений пока нет.</p>}
      {installed.map((s) => <div key={s.name} className="flex items-center gap-2 rounded-lg px-2 py-2 hover:bg-surface2"><span className="min-w-0 flex-1 break-all text-sm">{s.name}<span className="ml-2 text-xs text-faint">{s.transport} · {s.enabled ? 'настроен' : 'выключен'}</span></span><button className="p-1 text-faint hover:text-bad disabled:opacity-40" title={`Удалить ${s.name}`} disabled={!!removing} onClick={() => remove(s.name)}>{removing === s.name ? <Loader2 size={14} className="animate-spin" /> : <Trash2 size={14} />}</button></div>)}
      <p className="mt-2 text-xs text-faint">Codex подключает серверы при следующем сообщении. Статус «настроен» означает, что конфигурация сохранена.</p>
    </div>
    {editing && <Editor key={editing === 'custom' ? 'custom' : editing.name} server={editing === 'custom' ? null : editing} onClose={() => setEditing(null)} onSaved={changed} />}
    <div className="border-t border-line pt-3">
      <div className="text-sm font-medium">Каталог MCP</div>
      <a className="mt-1 inline-flex items-center gap-1 text-xs text-faint hover:text-fg" href="https://registry.modelcontextprotocol.io" target="_blank" rel="noreferrer">Официальный MCP Registry<ExternalLink size={11} /></a>
      <label className="my-3 flex items-center gap-2 rounded-lg border border-line px-3 py-2"><Search size={14} className="shrink-0 text-faint" /><input aria-label="Поиск MCP по имени" className="w-full bg-transparent text-sm outline-none" value={q} onChange={(e) => { searchRef.current = e.target.value; setQ(e.target.value); setLoading(!e.target.value.trim() || e.target.value.trim().length >= 3); setError(''); setServers([]); setCursor(null) }} placeholder="Поиск по имени: github, context7…" /></label>
      {q.trim().length > 0 && q.trim().length < 3 && <p className="text-xs text-faint">Введите минимум 3 символа.</p>}
      {error && <div role="alert" className="mb-3 text-xs text-bad">{error} <button className="underline" onClick={() => setReload((v) => v + 1)}>Повторить</button></div>}
      {servers.map((s) => <div key={s.name} className="mb-2 rounded-xl border border-line p-3"><div className="break-words text-sm font-medium">{s.title || s.name}</div>{s.title && <div className="break-all text-[11px] text-faint">{s.name}</div>}<p className="mt-1 text-xs text-muted">{s.description}</p><div className="mt-2 flex flex-wrap items-center gap-2"><span className="mr-auto text-[11px] text-faint">{s.version}</span>{s.repository?.url?.startsWith('https://') && <a className="text-xs text-muted hover:text-fg" href={s.repository.url} target="_blank" rel="noreferrer">Исходники ↗</a>}{recipes(s).length ? <button className={button} onClick={() => setEditing(s)}>Настроить</button> : <span className="text-[11px] text-faint">Нужна ручная настройка</span>}</div></div>)}
      {loading && <div role="status" className="flex items-center justify-center gap-2 py-4 text-xs text-faint"><Loader2 size={15} className="animate-spin" />Загружаю каталог…</div>}
      {!loading && !error && !servers.length && (!q.trim() || q.trim().length >= 3) && <p className="py-4 text-center text-sm text-faint">Серверы не найдены.</p>}
      {cursor && <button className={`${button} w-full`} disabled={loading} onClick={more}>Загрузить ещё</button>}
    </div>
  </div>
}
