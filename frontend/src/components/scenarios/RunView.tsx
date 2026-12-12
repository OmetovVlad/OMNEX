import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { ArrowLeft, Check, ChevronRight, ExternalLink, GitBranch, Globe, Menu, MessageSquare, RotateCcw, SkipForward, Square, Trash2, X } from '../../lib/icons'
import { api } from '../../api'
import { tokens as fmtTokens } from '../../lib/format'
import { openInBrowser, openScenarios, select, toast, toggleSidebar } from '../../store'
import { deleteRun, FINISHED, runAction, useScenarios } from '../../scenarios/store'
import type { Run, RunDiff, StepRun, Wait, WaitAction } from '../../scenarios/types'
import { Markdown, CopyButton } from '../Markdown'
import { RunStatusPill } from './ui'
import { ago, btn, chip, input, OUTCOME_LABEL, primary, span, STEP_STATUS, WAIT_KIND } from '../../scenarios/labels'

export function PageHeader({ title, subtitle, onBack, actions, icon }: { title: ReactNode; subtitle?: ReactNode; onBack?: () => void; actions?: ReactNode; icon?: ReactNode }) {
  return (
    <header className="pt-safe flex h-12 shrink-0 items-center gap-2 border-b border-line/60 px-2 md:px-4">
      <button aria-label="Меню" className="rounded-md p-1.5 text-muted hover:bg-surface2 md:hidden" onClick={() => toggleSidebar(true)}>
        <Menu size={19} />
      </button>
      {onBack && (
        <button aria-label="Назад" title="Назад" className="rounded-md p-1.5 text-muted hover:bg-surface2" onClick={onBack}>
          <ArrowLeft size={17} />
        </button>
      )}
      {icon}
      <div className="min-w-0 flex-1">
        <div className="truncate text-[14px] font-medium">{title}</div>
        {subtitle && <div className="truncate text-[11px] text-faint">{subtitle}</div>}
      </div>
      {actions}
    </header>
  )
}

const ACTION_LABEL: Record<WaitAction, string> = {
  approve: 'ОК, выкладывать', rework: 'Доработать', answer: 'Ответить', retry: 'Повторить шаг', skip: 'Пропустить шаг',
  more: 'Ещё круг', stand_start: 'Поднять стенд', stand_stop: 'Остановить стенд', cancel: 'Отменить прогон',
}

function WaitPanel({ run, wait }: { run: Run; wait: Wait }) {
  const [edit, setEdit] = useState(wait.edit ?? '')
  const [text, setText] = useState('')
  const [rework, setRework] = useState(false)
  const [busy, setBusy] = useState<WaitAction | null>(null)
  const has = (a: WaitAction) => wait.actions.includes(a)
  const act = async (action: WaitAction, value?: string) => {
    if (action === 'cancel' && !confirm('Отменить прогон? Рабочая копия будет убрана, опубликованное не откатывается.')) return
    setBusy(action)
    try {
      await runAction(run.id, action, value)
    } catch (e: any) {
      toast(e.message)
    } finally {
      setBusy(null)
    }
  }
  const editable = wait.edit !== null && wait.edit !== undefined
  const answer = has('answer')
  const approveLabel = editable ? 'Отправить' : wait.kind === 'approval' ? ACTION_LABEL.approve : 'ОК'
  const secondary: WaitAction[] = (['retry', 'skip', 'more', 'stand_start', 'stand_stop'] as WaitAction[]).filter(has)
  return (
    <section className={`rounded-xl border ${wait.user ? 'border-warn/50 bg-warn/5' : 'border-line bg-surface'}`}>
      <div className="px-4 pt-3">
        <div className={`text-[11px] font-medium uppercase tracking-wide ${wait.user ? 'text-warn' : 'text-muted'}`}>
          {WAIT_KIND[wait.kind] || 'Ожидание'}
          <span className="ml-2 font-normal normal-case tracking-normal text-faint">{ago(wait.since)}{wait.until ? ` · до ${new Date(wait.until * 1000).toLocaleString('ru-RU', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })}` : ''}</span>
        </div>
        <div className="mt-1 text-[15px] font-medium">{wait.title}</div>
      </div>
      {wait.text && <div className="max-h-[50vh] overflow-y-auto px-4 pt-2 text-sm"><Markdown text={wait.text} /></div>}
      <div className="space-y-2.5 px-4 pt-3 pb-3">
        {editable && (
          <div>
            <div className="mb-1 text-xs font-medium text-muted">Текст можно поправить перед отправкой</div>
            <textarea rows={Math.min(14, Math.max(4, edit.split('\n').length + 1))} className={`${input} resize-y leading-relaxed`} value={edit} onChange={(e) => setEdit(e.target.value)} />
          </div>
        )}
        {(answer || rework) && (
          <textarea autoFocus={rework} rows={4} className={`${input} resize-y leading-relaxed`} value={text} onChange={(e) => setText(e.target.value)}
            placeholder={rework ? 'Что доработать: агент получит этот комментарий целиком' : 'Ваш ответ — уйдёт агенту в ту же сессию'} />
        )}
        <div className="flex flex-wrap items-center gap-1.5">
          {has('approve') && !rework && (
            <button className={primary} disabled={!!busy || (editable && !edit.trim())} onClick={() => act('approve', editable ? edit : undefined)}>
              <Check size={14} /> {busy === 'approve' ? 'Отправка…' : approveLabel}
            </button>
          )}
          {answer && !rework && (
            <button className={primary} disabled={!!busy || !text.trim()} onClick={() => act('answer', text.trim())}>
              <MessageSquare size={14} /> {busy === 'answer' ? 'Отправка…' : ACTION_LABEL.answer}
            </button>
          )}
          {has('rework') && (rework ? (
            <>
              <button className={primary} disabled={!!busy || !text.trim()} onClick={() => act('rework', text.trim())}>
                <RotateCcw size={14} /> {busy === 'rework' ? 'Отправка…' : 'Вернуть на доработку'}
              </button>
              <button className={btn} onClick={() => setRework(false)}>Отмена</button>
            </>
          ) : (
            <button className={`${btn} border border-line`} disabled={!!busy} onClick={() => setRework(true)}><RotateCcw size={14} /> {ACTION_LABEL.rework}</button>
          ))}
          {!rework && secondary.map((a) => (
            <button key={a} className={`${btn} border border-line`} disabled={!!busy} onClick={() => act(a)}>
              {a === 'skip' ? <SkipForward size={14} /> : a === 'stand_start' ? <Globe size={14} /> : a === 'stand_stop' ? <Square size={13} /> : <RotateCcw size={14} />}
              {busy === a ? '…' : ACTION_LABEL[a]}
            </button>
          ))}
          {wait.sid && (
            <button className={btn} onClick={() => select(wait.sid!)}><MessageSquare size={14} /> Открыть чат</button>
          )}
          {has('cancel') && !rework && (
            <button className={`${btn} ml-auto hover:text-bad`} disabled={!!busy} onClick={() => act('cancel')}><X size={14} /> {ACTION_LABEL.cancel}</button>
          )}
        </div>
      </div>
    </section>
  )
}

function StepItem({ step, open, onToggle, last }: { step: StepRun; open: boolean; onToggle: () => void; last: boolean }) {
  const st = STEP_STATUS[step.status] || { label: step.status, dot: 'bg-line' }
  const outcome = step.outcome ? OUTCOME_LABEL[step.outcome] || step.outcome : null
  const hasBody = !!step.output?.trim() || Object.keys(step.data || {}).length > 0
  return (
    <li className="relative pl-6">
      {!last && <span className="absolute top-4 bottom-0 left-[7px] w-px bg-line" aria-hidden />}
      <span className={`absolute top-[7px] left-[3px] size-[9px] rounded-full ${st.dot}`} aria-hidden />
      <div className="rounded-lg hover:bg-surface2/40">
        <button onClick={onToggle} disabled={!hasBody} className="flex w-full items-start gap-2 px-2 py-1.5 text-left disabled:cursor-default">
          <span className="min-w-0 flex-1">
            <span className="flex flex-wrap items-baseline gap-x-2">
              <span className="text-sm font-medium">{step.title}</span>
              {step.visit > 1 && <span className="meta">#{step.visit}</span>}
              <span className={`text-xs ${step.status === 'failed' ? 'text-bad' : step.status === 'running' ? 'text-accent' : 'text-muted'}`}>
                {step.status === 'done' && outcome ? outcome : st.label}{step.status !== 'done' && outcome ? ` · ${outcome}` : ''}
              </span>
            </span>
            <span className="meta mt-0.5 flex flex-wrap gap-x-3">
              <span>{span(step.started, step.ended)}</span>
              {step.tokens > 0 && <span>{fmtTokens(step.tokens)} ток.</span>}
            </span>
          </span>
          {hasBody && <ChevronRight size={14} className={`mt-1 shrink-0 text-faint transition-transform ${open ? 'rotate-90' : ''}`} />}
        </button>
        {step.sid && (
          <div className="px-2 pb-1">
            <button className="flex items-center gap-1 text-xs text-accent hover:underline" onClick={() => select(step.sid!)}><MessageSquare size={12} /> Открыть чат шага</button>
          </div>
        )}
        {open && hasBody && (
          <div className="mx-2 mb-2 space-y-2 rounded-lg border border-line/70 bg-bg px-3 py-2">
            {step.output?.trim() && <div className="text-sm"><Markdown text={step.output} /></div>}
            {Object.keys(step.data || {}).length > 0 && (
              <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 border-t border-line/50 pt-2 text-xs">
                {Object.entries(step.data).map(([k, v]) => (
                  <div key={k} className="contents">
                    <dt className="font-mono text-faint">{k}</dt>
                    <dd className="min-w-0 break-words font-mono text-muted">{typeof v === 'string' ? v : JSON.stringify(v)}</dd>
                  </div>
                ))}
              </dl>
            )}
          </div>
        )}
      </div>
    </li>
  )
}

function Steps({ run }: { run: Run }) {
  const lastKey = run.steps.at(-1)?.key
  const [open, setOpen] = useState<Set<string>>(() => new Set(lastKey ? [lastKey] : []))
  if (!run.steps.length) return <div className="py-8 text-center text-sm text-faint">Шаги ещё не начались</div>
  return (
    <ol className="space-y-0.5">
      {run.steps.map((s, i) => (
        <StepItem key={s.key} step={s} last={i === run.steps.length - 1} open={open.has(s.key)}
          onToggle={() => setOpen((prev) => { const next = new Set(prev); if (next.has(s.key)) next.delete(s.key); else next.add(s.key); return next })} />
      ))}
    </ol>
  )
}

type PatchFile = { path: string; lines: string[] }

function splitPatch(patch: string): PatchFile[] {
  const out: PatchFile[] = []
  for (const line of patch.split('\n')) {
    const m = line.match(/^diff --git a\/(.+?) b\/(.+)$/)
    if (m) out.push({ path: m[2], lines: [] })
    else if (out.length) out[out.length - 1].lines.push(line)
  }
  return out
}

function PatchFileView({ file, stat }: { file: PatchFile; stat?: { added: number; removed: number } }) {
  const [open, setOpen] = useState(file.lines.length < 300)
  const [all, setAll] = useState(false)
  const body = file.lines.filter((l) => !/^(index |--- |\+\+\+ |new file mode|deleted file mode|similarity index|rename (from|to) )/.test(l))
  const shown = all ? body : body.slice(0, 400)
  return (
    <div className="overflow-hidden rounded-md border border-line/70">
      <button onClick={() => setOpen(!open)} className="flex w-full items-center gap-2 bg-surface px-3 py-1.5 text-left font-mono text-xs hover:bg-surface2">
        <ChevronRight size={12} className={`shrink-0 text-faint transition-transform ${open ? 'rotate-90' : ''}`} />
        <span className="min-w-0 flex-1 truncate">{file.path}</span>
        {stat && <><span className="text-ok">+{stat.added}</span><span className="text-bad">−{stat.removed}</span></>}
      </button>
      {open && (
        <div className="overflow-x-auto bg-code font-mono text-[12px] leading-[1.55]">
          {shown.map((l, i) => {
            const cls = l.startsWith('@@') ? 'text-info bg-surface2/50' : l.startsWith('+') ? 'bg-add-bg text-add-fg' : l.startsWith('-') ? 'bg-del-bg text-del-fg' : 'text-muted'
            return <div key={i} className={`w-max min-w-full whitespace-pre px-3 ${cls}`}>{l || ' '}</div>
          })}
          {body.length > shown.length && (
            <button className="w-full border-t border-line/60 py-1 text-[11px] text-faint hover:text-fg" onClick={() => setAll(true)}>Показать ещё {body.length - shown.length} строк</button>
          )}
        </div>
      )}
    </div>
  )
}

function Changes({ run }: { run: Run }) {
  const [diff, setDiff] = useState<RunDiff | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const load = () => {
    setLoading(true)
    api<RunDiff>(`/api/scenarios/runs/${encodeURIComponent(run.id)}/diff`)
      .then((d) => { setDiff(d); setError(null) })
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false))
  }
  // eslint-disable-next-line react-hooks/exhaustive-deps -- перезагрузка при смене прогона или его ветки
  useEffect(load, [run.id, run.branch])
  const files = useMemo(() => (diff ? splitPatch(diff.patch || '') : []), [diff])
  if (loading && !diff) return <div className="py-8 text-center text-2xl text-accent"><span className="spin-star">✻</span></div>
  if (error) return <div className="rounded-lg border border-line px-3 py-6 text-center text-sm text-faint">{error}</div>
  if (!diff || !diff.files.length) return <div className="rounded-lg border border-dashed border-line px-3 py-6 text-center text-sm text-faint">Изменений пока нет</div>
  const added = diff.files.reduce((n, f) => n + f.added, 0)
  const removed = diff.files.reduce((n, f) => n + f.removed, 0)
  const stats = new Map(diff.files.map((f) => [f.path, f]))
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted">
        <span>{diff.files.length} файлов</span>
        <span className="text-ok">+{added}</span>
        <span className="text-bad">−{removed}</span>
        {diff.base && <span className="meta">{diff.base.slice(0, 8)}..{diff.head?.slice(0, 8) || 'HEAD'}</span>}
        <button className="ml-auto text-accent hover:underline" onClick={load}>Обновить</button>
      </div>
      {files.length
        ? files.map((f) => <PatchFileView key={f.path} file={f} stat={stats.get(f.path)} />)
        : diff.files.map((f) => (
          <div key={f.path} className="flex items-center gap-2 rounded-md border border-line/70 px-3 py-1.5 font-mono text-xs">
            <span className="min-w-0 flex-1 truncate">{f.path}</span><span className="text-ok">+{f.added}</span><span className="text-bad">−{f.removed}</span>
          </div>
        ))}
      {diff.truncated && <div className="text-center text-xs text-faint">Патч слишком большой и показан не целиком</div>}
    </div>
  )
}

function Journal({ run }: { run: Run }) {
  if (!run.events.length) return <div className="py-8 text-center text-sm text-faint">Журнал пуст</div>
  return (
    <ol className="space-y-1 font-mono text-[12px]">
      {run.events.map((e, i) => (
        <li key={i} className="flex gap-3">
          <span className="shrink-0 text-faint">{new Date(e.at * 1000).toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit' })}</span>
          <span className={`min-w-0 whitespace-pre-wrap break-words ${e.level === 'error' ? 'text-bad' : e.level === 'warn' ? 'text-warn' : 'text-muted'}`}>{e.text}</span>
        </li>
      ))}
    </ol>
  )
}

type Tab = 'steps' | 'changes' | 'journal'

export function RunView({ id }: { id: string }) {
  const run = useScenarios((s) => (s.run?.id === id ? s.run : null))
  const summary = useScenarios((s) => s.runs.find((r) => r.id === id))
  const error = useScenarios((s) => s.runError)
  const [tab, setTab] = useState<Tab>('steps')
  const back = () => openScenarios({ view: 'list' })
  const title = run?.issue ? `${run.issue.identifier} · ${run.issue.title}` : run?.title || summary?.title || 'Прогон'
  const finished = run ? FINISHED.has(run.status) : false
  const cancel = async () => {
    if (!run || !confirm('Отменить прогон? Рабочая копия будет убрана, опубликованное не откатывается.')) return
    try { await runAction(run.id, 'cancel') } catch (e: any) { toast(e.message) }
  }
  const remove = async () => {
    if (!run || !confirm('Удалить прогон из истории?')) return
    try { await deleteRun(run.id); back() } catch (e: any) { toast(e.message) }
  }
  return (
    <div className="flex h-full min-w-0 flex-1 flex-col">
      <PageHeader title={title} subtitle={run?.scenario_name || summary?.scenario_name} onBack={back}
        actions={run && (finished
          ? <button className={`${btn} hover:text-bad`} onClick={remove} title="Удалить из истории"><Trash2 size={14} /><span className="max-sm:hidden">Удалить</span></button>
          : <button className={`${btn} hover:text-bad`} onClick={cancel} title="Отменить прогон"><X size={14} /><span className="max-sm:hidden">Отменить</span></button>)} />
      <div className="min-h-0 flex-1 overflow-y-auto">
        {!run ? (
          error
            ? <div className="mx-auto layout-content px-4 py-10 text-center text-sm text-muted">{error}</div>
            : <div className="py-20 text-center text-3xl text-accent"><span className="spin-star">✻</span></div>
        ) : (
          <div className="mx-auto layout-content space-y-4 px-4 py-5 max-md:pb-[calc(1.5rem+var(--sab))] md:px-6">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 text-xs text-muted">
              <RunStatusPill run={run} />
              {run.issue?.url && (
                <a href={run.issue.url} target="_blank" rel="noreferrer" className="flex items-center gap-1 text-accent hover:underline">
                  <ExternalLink size={12} /> {run.issue.identifier}{run.issue.state ? ` · ${run.issue.state}` : ''}
                </a>
              )}
              {run.branch && (
                <span className="flex min-w-0 items-center gap-1 font-mono">
                  <GitBranch size={12} className="shrink-0" /> <span className="truncate">{run.branch}</span>
                  <CopyButton text={run.branch} />
                </span>
              )}
              <span>{run.started ? `${span(run.started, run.ended)}` : `создан ${ago(run.created)}`}</span>
              {run.usage?.tokens > 0 && <span>{fmtTokens(run.usage.tokens)} токенов</span>}
              {run.stand && run.stand.status !== 'stopped' && (
                <span className="flex items-center gap-1">
                  <Globe size={12} /> стенд: {({ starting: 'запускается', running: 'работает', failed: 'ошибка' } as Record<string, string>)[run.stand.status] || run.stand.status}
                  {run.stand.status === 'running' && run.stand.url && <button className="text-accent hover:underline" onClick={() => openInBrowser(run.stand!.url!)}>открыть</button>}
                </span>
              )}
            </div>
            {run.input?.text && (
              <details className="rounded-lg border border-line/70 bg-surface px-3 py-2 text-sm">
                <summary className="cursor-pointer text-xs text-muted">Текст задачи</summary>
                <div className="mt-1.5 whitespace-pre-wrap text-sm">{run.input.text}</div>
              </details>
            )}
            {/* Новое ожидание — новый черновик: ключ сбрасывает состояние панели. */}
            {run.wait && <WaitPanel key={`${run.wait.step}:${run.wait.since}`} run={run} wait={run.wait} />}
            <div className="flex flex-wrap gap-1.5" role="tablist">
              {([['steps', `Шаги ${run.steps.length}`], ['changes', 'Изменения'], ['journal', `Журнал ${run.events.length}`]] as [Tab, string][]).map(([t, l]) => (
                <button key={t} role="tab" aria-selected={tab === t} className={chip(tab === t)} onClick={() => setTab(t)}>{l}</button>
              ))}
            </div>
            {tab === 'steps' && <Steps key={run.id} run={run} />}
            {tab === 'changes' && <Changes run={run} />}
            {tab === 'journal' && <Journal run={run} />}
          </div>
        )}
      </div>
    </div>
  )
}
