import { FolderOpen, Trash2, User } from '../lib/icons'
import { Window } from './Window'
import { useState } from 'react'
import { Select } from './Dropdown'
import { api } from '../api'
import { baseName } from '../lib/format'
import { toast, invalidateCaps } from '../store'
import type { Engine } from '../types'

export type Skill = {
  readOnly?: boolean
  scope: 'user' | 'project'; name: string; description: string; body: string; path: string
  extra: Record<string, string>; files: string[]
}

const TEMPLATE = `# Название

## Когда применять
- …

## Что делать
1. …
2. …

## Чего не делать
- …
`

const input = 'w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm outline-none placeholder:text-faint focus:border-faint'

function slug(s: string) {
  const tr: Record<string, string> = { а: 'a', б: 'b', в: 'v', г: 'g', д: 'd', е: 'e', ё: 'e', ж: 'zh', з: 'z', и: 'i', й: 'y', к: 'k', л: 'l', м: 'm', н: 'n', о: 'o', п: 'p', р: 'r', с: 's', т: 't', у: 'u', ф: 'f', х: 'h', ц: 'ts', ч: 'ch', ш: 'sh', щ: 'sch', ъ: '', ы: 'y', ь: '', э: 'e', ю: 'yu', я: 'ya' }
  return [...s.toLowerCase()].map((c) => tr[c] ?? c).join('').replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 63)
}

/** Создание и правка своего скилла (SKILL.md). */
export function SkillEditor({ skill, cwd: initialCwd, projects = [], engine = 'claude', onClose, onSaved }: {
  engine?: Engine
  skill: Skill | null
  cwd: string | null
  projects?: string[]
  onClose: () => void
  onSaved: () => void
}) {
  const [cwd, setCwd] = useState<string | null>(initialCwd || projects[0] || null)
  const [scope, setScope] = useState<'user' | 'project'>(skill?.scope || 'user')
  const [name, setName] = useState(skill?.name || '')
  const [nameTouched, setNameTouched] = useState(!!skill)
  const [title, setTitle] = useState('')
  const [description, setDescription] = useState(skill?.description || '')
  const [body, setBody] = useState(skill?.body || TEMPLATE)
  const [busy, setBusy] = useState(false)

  const save = async () => {
    setBusy(true)
    try {
      await api('/api/skills', { method: 'POST', json: { engine, scope, cwd, name, description, body, original: skill?.name } })
      toast(skill ? 'Скилл сохранён' : `Скилл ${engine === 'codex' ? '$' : '/'}${name} создан`)
      invalidateCaps()
      onSaved()
    } catch (e: any) {
      toast(e.message)
    } finally {
      setBusy(false)
    }
  }

  const remove = async () => {
    if (!skill || !confirm(`Удалить скилл ${engine === 'codex' ? '$' : '/'}${skill.name}?`)) return
    try {
      await api(`/api/skills/${skill.scope}/${skill.name}?engine=${engine}&cwd=${encodeURIComponent(cwd || '')}`, { method: 'DELETE' })
      toast('Скилл удалён')
      invalidateCaps()
      onSaved()
    } catch (e: any) {
      toast(e.message)
    }
  }

  return (
    <Window id="skill-editor" title={skill ? `Скилл ${engine === 'codex' ? '$' : '/'}${skill.name}` : 'Новый скилл'} size={{ w: 680, h: 720 }} min={{ w: 420, h: 360 }} onClose={onClose}
      actions={<>{skill && (
            <button title="Удалить" onClick={remove} aria-label="Удалить" className="window-btn hover:!bg-bad/10 hover:!text-bad"><Trash2 size={14} /></button>
          )}</>}>

        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-4 py-4">
          {!skill && (
            <div className="grid grid-cols-2 gap-2">
              {([['user', User, 'Личный', 'во всех проектах'], ['project', FolderOpen, 'Этого проекта', cwd ? baseName(cwd) : 'нет проекта']] as const).map(([v, Icon, l, hint]) => (
                <button
                  key={v}
                  disabled={v === 'project' && !cwd}
                  onClick={() => setScope(v)}
                  className={`rounded-xl border px-3 py-2.5 text-left disabled:opacity-40 ${scope === v ? 'border-accent bg-accent/10' : 'border-line hover:border-faint'}`}
                >
                  <div className="flex items-center gap-1.5 text-sm font-medium"><Icon size={14} className="text-accent" /> {l}</div>
                  <div className="mt-0.5 truncate text-[11px] text-faint">{hint}</div>
                </button>
              ))}
            </div>
          )}

          {!skill && scope === 'project' && projects.length > 0 && (
            <div>
              <label className="mb-1 block text-xs font-medium text-muted">Проект</label>
              <Select
                className={input}
                title="Проект"
                value={cwd || ''}
                onChange={setCwd}
                options={projects.map((p) => ({ value: p, label: baseName(p), hint: p }))}
              />
            </div>
          )}

          {!skill && (
            <div>
              <label className="mb-1 block text-xs font-medium text-muted">Название</label>
              <input
                className={input}
                placeholder="Например: Ревью кода по нашим правилам"
                value={title}
                onChange={(e) => {
                  setTitle(e.target.value)
                  if (!nameTouched) setName(slug(e.target.value))
                }}
              />
            </div>
          )}

          <div>
            <label className="mb-1 block text-xs font-medium text-muted">Команда</label>
            <div className="flex items-center rounded-lg border border-line bg-bg focus-within:border-faint">
              <span className="pl-3 font-mono text-sm text-faint">{engine === 'codex' ? '$' : '/'}</span>
              <input
                className="w-full bg-transparent px-1 py-2 font-mono text-sm outline-none placeholder:text-faint"
                placeholder="code-review"
                value={name}
                onChange={(e) => {
                  setNameTouched(true)
                  setName(e.target.value.toLowerCase().replace(/[^a-z0-9-]/g, ''))
                }}
              />
            </div>
            <div className="mt-1 text-[11px] text-faint">латиница, цифры и дефис — так скилл вызывается через «{engine === 'codex' ? '$' : '/'}»</div>
          </div>

          <div>
            <label className="mb-1 block text-xs font-medium text-muted">Когда применять</label>
            <textarea
              rows={3}
              className={`${input} resize-y leading-relaxed`}
              placeholder="Используй, когда пользователь просит проверить код перед коммитом или сделать ревью изменений."
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
            <div className="mt-1 text-[11px] text-faint">По этому описанию {engine === 'codex' ? 'Codex' : 'Claude'} сам решает, когда подключить скилл, — опишите конкретные ситуации и фразы.</div>
          </div>

          <div className="flex min-h-[240px] flex-col">
            <label className="mb-1 block text-xs font-medium text-muted">Инструкции (Markdown)</label>
            <textarea
              className={`${input} min-h-[240px] flex-1 resize-y font-mono text-[13px] leading-relaxed`}
              value={body}
              onChange={(e) => setBody(e.target.value)}
            />
          </div>

          {skill?.files?.length ? (
            <div className="text-[11px] text-faint">Дополнительные файлы скилла: {skill.files.join(', ')} — их можно менять через проводник или попросив {engine === 'codex' ? 'Codex' : 'Claude'}.</div>
          ) : null}
          {skill && <div className="break-all font-mono text-[11px] text-faint">{skill.path}</div>}
        </div>

        <div className="flex shrink-0 justify-end gap-2 border-t border-line/60 px-4 py-3 safe-bottom">
          <button className="rounded-lg px-4 py-2 text-sm text-muted hover:bg-surface2" onClick={onClose}>Отмена</button>
          <button
            disabled={busy || !name || !description.trim() || !body.trim()}
            onClick={save}
            className="rounded-lg bg-accent px-4 py-2 text-sm font-medium text-on-accent hover:bg-accent-hi disabled:opacity-40"
          >
            {busy ? 'Сохранение…' : skill ? 'Сохранить' : 'Создать скилл'}
          </button>
        </div>
    </Window>
  )
}
