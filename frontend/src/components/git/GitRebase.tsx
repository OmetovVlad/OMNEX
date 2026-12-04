import { ArrowDown, ArrowUp, GitBranch, GripVertical, TriangleAlert } from '../../lib/icons'
import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { api } from '../../api'
import { formatDate } from './GitGraph'
import { spinner } from './GitUi'

export type RebaseAction = 'pick' | 'reword' | 'squash' | 'fixup' | 'drop'
type PlanCommit = { hash: string; short: string; author: string; email: string; date: number; message: string; pushed: boolean }
type Row = PlanCommit & { action: RebaseAction; edited: string }
export type RebaseStep = { hash: string; action: RebaseAction; message?: string }

const ACTIONS: { value: RebaseAction; label: string; key: string; ru: string; hint: string }[] = [
  { value: 'pick', label: 'pick', key: 'p', ru: 'з', hint: 'оставить как есть' },
  { value: 'reword', label: 'reword', key: 'r', ru: 'к', hint: 'оставить, изменить сообщение' },
  { value: 'squash', label: 'squash', key: 's', ru: 'ы', hint: 'склеить с коммитом ниже, сообщения объединить' },
  { value: 'fixup', label: 'fixup', key: 'f', ru: 'а', hint: 'склеить с коммитом ниже, сообщение выбросить' },
  { value: 'drop', label: 'drop', key: 'd', ru: 'в', hint: 'выбросить коммит' },
]
const query = (params: Record<string, string | null | undefined>) =>
  new URLSearchParams(Object.entries(params).filter(([, v]) => v !== null && v !== undefined).map(([k, v]) => [k, String(v)])).toString()

export function RebaseDialog({ root, base, baseLabel, dirty, onClose, onRun }: {
  root: string; base: string | null; baseLabel: string; dirty: boolean
  onClose: () => void
  onRun: (todo: RebaseStep[], autostash: boolean) => Promise<boolean>
}) {
  const [rows, setRows] = useState<Row[] | null>(null)
  const [original, setOriginal] = useState('')
  const [branch, setBranch] = useState<string | null>(null)
  const [error, setError] = useState('')
  const [index, setIndex] = useState(0)
  const [drag, setDrag] = useState<number | null>(null)
  const [autostash, setAutostash] = useState(dirty)
  const [running, setRunning] = useState(false)
  const list = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const controller = new AbortController()
    api<{ branch: string | null; commits: PlanCommit[] }>(`/api/git/rebase-plan?${query({ path: root, base })}`, { signal: controller.signal })
      .then((d) => {
        setBranch(d.branch)
        // Новые сверху, как в графе; git получит список в обратном порядке
        const shown = d.commits.slice().reverse()
        setRows(shown.map((c) => ({ ...c, action: 'pick', edited: c.message })))
        setOriginal(shown.map((c) => c.hash).join())
        setTimeout(() => list.current?.focus(), 0)
      })
      .catch((e) => { if (!controller.signal.aborted) setError(e.message) })
    return () => controller.abort()
  }, [root, base])

  const set = (i: number, patch: Partial<Row>) => setRows((r) => r && r.map((row, k) => (k === i ? { ...row, ...patch } : row)))
  const move = (from: number, to: number) => {
    if (!rows || to < 0 || to >= rows.length || from === to) return
    const next = rows.slice()
    const [row] = next.splice(from, 1)
    next.splice(to, 0, row)
    setRows(next)
    setIndex(to)
  }

  const kept = rows ? rows.filter((r) => r.action !== 'drop') : []
  const bottom = kept[kept.length - 1] // самый старый из оставшихся — его не с чем склеить
  const problem = !rows ? '' : !kept.length ? 'Нельзя выбросить все коммиты — для этого есть «Сбросить ветку».'
    : bottom.action === 'squash' || bottom.action === 'fixup' ? `Нижний коммит ${bottom.short} не с чем склеить: squash и fixup объединяют с коммитом ниже.`
    : rows.some((r) => r.action === 'reword' && !r.edited.trim()) ? 'У коммита для reword пустое сообщение.' : ''
  const order = !!rows && rows.map((r) => r.hash).join() !== original
  const changed = order || (!!rows && rows.some((r) => r.action !== 'pick' || r.edited.trim() !== r.message))
  const pushed = rows?.some((r) => r.pushed && r.action !== 'pick') || (order && rows?.some((r) => r.pushed))
  const resulting = rows ? rows.filter((r) => r.action === 'pick' || r.action === 'reword').length : 0

  const start = async () => {
    if (!rows || problem || running) return
    setRunning(true)
    const todo: RebaseStep[] = rows.slice().reverse().map((r) => ({
      hash: r.hash, action: r.action === 'pick' && r.edited.trim() !== r.message ? 'reword' : r.action,
      ...(r.action === 'reword' || r.edited.trim() !== r.message ? { message: r.edited.trim() } : {}),
    }))
    const ok = await onRun(todo, autostash)
    setRunning(false)
    if (ok) onClose()
  }

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (!rows || (e.target as HTMLElement).closest('textarea, select')) return
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault()
      const to = index + (e.key === 'ArrowDown' ? 1 : -1)
      if (e.altKey) move(index, to)
      else setIndex(Math.max(0, Math.min(rows.length - 1, to)))
      return
    }
    const action = ACTIONS.find((a) => a.key === e.key.toLowerCase() || a.ru === e.key.toLowerCase())
    if (action && !e.ctrlKey && !e.metaKey && !e.altKey) { e.preventDefault(); set(index, { action: action.value }) }
  }

  return createPortal(
    <div className="fixed inset-0 z-[75] flex items-start justify-center bg-black/35 p-4 pt-[6vh]" onMouseDown={(e) => { if (e.target === e.currentTarget && !running) onClose() }}>
      <div role="dialog" aria-modal="true" aria-label="Интерактивный rebase" onKeyDown={(e) => { if (e.key === 'Escape' && !running) { e.preventDefault(); e.stopPropagation(); onClose() } }}
        className="git-client fade-in flex max-h-[86vh] w-full max-w-3xl flex-col rounded-xl border border-line bg-surface shadow-[0_24px_70px_-14px_rgba(0,0,0,0.6)]">
        <div className="shrink-0 border-b border-line px-4 py-3">
          <h2 className="flex items-center gap-2 text-[14px] font-semibold"><GitBranch size={16} className="text-muted" />Интерактивный rebase{branch ? ` «${branch}»` : ''}</h2>
          <p className="mt-0.5 text-[11.5px] text-faint">Коммиты после {baseLabel}{rows ? ` · ${rows.length}` : ''}. Перетащите строку или Alt+↑↓, чтобы поменять порядок; клавиши P R S F D меняют действие.</p>
        </div>
        {error ? <p className="p-4 text-xs whitespace-pre-wrap text-bad">{error}</p>
          : !rows ? <div className="flex items-center gap-2 p-4 text-xs text-faint">{spinner(13)} Загрузка коммитов…</div>
          : <div ref={list} tabIndex={0} role="listbox" aria-label="Коммиты для rebase" onKeyDown={onKeyDown} className="min-h-0 flex-1 overflow-y-auto py-1 outline-none">
            {rows.map((r, i) => {
              const into = r.action === 'squash' || r.action === 'fixup'
              const subject = (r.edited.split('\n')[0] || r.message.split('\n')[0]).trim()
              return <div key={r.hash} role="option" aria-selected={i === index} draggable={!running}
                onDragStart={(e) => { setDrag(i); e.dataTransfer.effectAllowed = 'move' }} onDragEnd={() => setDrag(null)}
                onDragOver={(e) => { if (drag !== null) e.preventDefault() }} onDrop={(e) => { e.preventDefault(); if (drag !== null) move(drag, i); setDrag(null) }}
                onClick={() => setIndex(i)}
                className={`git-rebase-row is-${r.action} ${i === index ? 'is-selected' : ''} ${drag === i ? 'opacity-40' : ''}`}>
                <div className="flex items-center gap-2 px-2">
                  <GripVertical size={14} className="shrink-0 cursor-grab text-faint" />
                  <select value={r.action} onChange={(e) => set(i, { action: e.target.value as RebaseAction })} aria-label={`Действие для ${r.short}`}
                    className={`git-rebase-action is-${r.action}`}>
                    {ACTIONS.map((a) => <option key={a.value} value={a.value}>{a.label}</option>)}
                  </select>
                  <span className="shrink-0 font-mono text-[11px] text-info">{r.short}</span>
                  {into && <span className="shrink-0 text-[11px] text-faint" title="Склеится с коммитом ниже">↓</span>}
                  <span className={`min-w-0 flex-1 truncate text-[12.5px] ${r.action === 'drop' ? 'text-faint line-through' : into ? 'text-muted' : ''}`} title={r.edited}>{subject}</span>
                  {r.pushed && <span title="Уже на сервере" className="shrink-0 rounded-sm bg-surface2 px-1 text-[10px] text-faint">на сервере</span>}
                  <span className="hidden w-24 shrink-0 truncate text-right text-[11px] text-faint sm:inline">{formatDate(r.date, false, true)}</span>
                  <span className="flex shrink-0">
                    <button disabled={i === 0} onClick={(e) => { e.stopPropagation(); move(i, i - 1) }} title="Выше (новее)" aria-label="Выше" className="git-tool-icon"><ArrowUp size={12} /></button>
                    <button disabled={i === rows.length - 1} onClick={(e) => { e.stopPropagation(); move(i, i + 1) }} title="Ниже (старше)" aria-label="Ниже" className="git-tool-icon"><ArrowDown size={12} /></button>
                  </span>
                </div>
                {i === index && (r.action === 'reword' || r.action === 'pick') && <div className="mt-1.5 pr-3 pl-9">
                  <textarea value={r.edited} rows={Math.min(8, Math.max(2, r.edited.split('\n').length))} aria-label="Сообщение коммита"
                    onChange={(e) => set(i, { edited: e.target.value, action: r.action === 'pick' && e.target.value.trim() !== r.message ? 'reword' : r.action })}
                    className="block w-full resize-y rounded-md border border-line bg-bg px-2.5 py-1.5 font-sans text-[12.5px] outline-none focus:border-accent/60" />
                </div>}
              </div>
            })}
          </div>}
        <div className="shrink-0 space-y-2 border-t border-line px-4 py-3 text-xs">
          <div className="flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-faint">
            {ACTIONS.map((a) => <span key={a.value}><span className={`git-rebase-chip is-${a.value}`}>{a.key.toUpperCase()}</span> {a.label} — {a.hint}</span>)}
          </div>
          {problem && <p className="flex items-center gap-1.5 text-bad"><TriangleAlert size={13} />{problem}</p>}
          {!problem && pushed && <p className="flex items-center gap-1.5 text-warn"><TriangleAlert size={13} />Часть изменённых коммитов уже на сервере — после rebase понадобится Push с --force-with-lease.</p>}
          <div className="flex flex-wrap items-center gap-3">
            {dirty && <label className="flex cursor-pointer items-center gap-1.5 text-muted"><input type="checkbox" checked={autostash} onChange={(e) => setAutostash(e.target.checked)} className="accent-[var(--color-accent)]" />Спрятать незакоммиченные изменения на время rebase</label>}
            <span className="ml-auto text-faint">{rows ? `Останется коммитов: ${resulting}` : ''}</span>
            <button onClick={onClose} disabled={running} className="rounded-md border border-line px-3 py-1.5 text-[13px] hover:bg-surface2">Отмена</button>
            <button onClick={() => void start()} disabled={!rows || !!problem || running || !changed || (dirty && !autostash)}
              title={dirty && !autostash ? 'Есть незакоммиченные изменения — включите «Спрятать…»' : undefined}
              className="flex items-center gap-1.5 rounded-md bg-accent px-3 py-1.5 text-[13px] font-medium text-on-accent hover:brightness-110 disabled:opacity-40">
              {running && spinner(13)} Начать rebase
            </button>
          </div>
        </div>
      </div>
    </div>,
    document.body,
  )
}
