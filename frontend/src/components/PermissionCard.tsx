import { ShieldAlert, ShieldCheck, ShieldX } from '../lib/icons'
import { memo, useState } from 'react'
import { answerPermission, setPrefs, useStore } from '../store'
import { EDIT_TOOLS, toolName, toolSummary } from '../lib/tools'
import type { Item } from '../types'
import { LinkText } from './Links'
import { Markdown } from './Markdown'
import { ToolBody } from './ToolCard'
import { findByAgentId, useAgents } from '../agents'

type Perm = Extract<Item, { kind: 'permission' }>

const btn = 'rounded-md px-3 py-1.5 text-sm font-medium transition-colors disabled:opacity-50'

function Resolved({ item }: { item: Perm }) {
  const map = {
    allowed: [ShieldCheck, 'text-ok', 'Разрешено'],
    always: [ShieldCheck, 'text-ok', 'Разрешено навсегда'],
    denied: [ShieldX, 'text-bad', 'Запрещено'],
    pending: [ShieldAlert, 'text-warn', ''],
  } as const
  const [Icon, cls, label] = map[item.state]
  return (
    <div className={`flex items-center gap-1.5 pl-[18px] text-xs ${cls}`}>
      <Icon size={13} />
      {label}: {toolName(item.tool)}
    </div>
  )
}

function Questions({ sid, item }: { sid: string; item: Perm }) {
  const questions: any[] = item.input.questions || []
  const [answers, setAnswers] = useState<Record<string, string[]>>({})
  const [other, setOther] = useState<Record<string, string>>({})
  const toggle = (q: any, label: string) => {
    const cur = answers[q.question] || []
    const next = q.multiSelect ? (cur.includes(label) ? cur.filter((x) => x !== label) : [...cur, label]) : [label]
    setAnswers({ ...answers, [q.question]: next })
  }
  const final = Object.fromEntries(
    questions.map((q) => [q.question, [...(answers[q.question] || []), ...(other[q.question]?.trim() ? [other[q.question].trim()] : [])].join(', ')]),
  )
  const ready = questions.every((q) => final[q.question])
  return (
    <div className="space-y-4">
      {questions.map((q, i) => (
        <div key={i} className="space-y-2">
          {q.header && <div className="text-[11px] font-semibold uppercase tracking-wide text-accent">{q.header}</div>}
          <div className="font-medium"><LinkText text={String(q.question ?? '')} /></div>
          <div className="grid gap-1.5">
            {(q.options || []).map((o: any) => {
              const on = (answers[q.question] || []).includes(o.label)
              return (
                <button
                  key={o.label}
                  onClick={() => toggle(q, o.label)}
                  className={`rounded-lg border px-3 py-2 text-left text-sm transition-colors ${on ? 'border-accent bg-accent/10' : 'border-line hover:border-faint'}`}
                >
                  <div className="font-medium">{o.label}</div>
                  {o.description && <div className="mt-0.5 text-xs text-muted">{o.description}</div>}
                </button>
              )
            })}
            <input
              className="rounded-lg border border-line bg-transparent px-3 py-2 text-sm outline-none placeholder:text-faint focus:border-faint"
              placeholder="Свой вариант…"
              value={other[q.question] || ''}
              onChange={(e) => setOther({ ...other, [q.question]: e.target.value })}
            />
          </div>
        </div>
      ))}
      <div className="flex gap-2">
        <button
          disabled={!ready}
          className={`${btn} bg-accent text-on-accent hover:bg-accent-hi`}
          onClick={() => answerPermission(sid, item.token, 'allow', { updated_input: { ...item.input, answers: final } })}
        >
          Ответить
        </button>
        <button className={`${btn} text-muted hover:bg-surface2`} onClick={() => answerPermission(sid, item.token, 'deny', { message: 'Пользователь отказался отвечать' })}>
          Пропустить
        </button>
      </div>
    </div>
  )
}

function Plan({ sid, item }: { sid: string; item: Perm }) {
  const [feedback, setFeedback] = useState('')
  return (
    <div className="space-y-3">
      <div className="max-h-[60vh] overflow-auto rounded-lg border border-line bg-bg/60 p-4 text-[14.5px]">
        <Markdown text={item.input.plan || ''} />
      </div>
      <div className="flex flex-wrap gap-2">
        <button
          className={`${btn} bg-accent text-on-accent hover:bg-accent-hi`}
          onClick={() => {
            setPrefs(sid, { mode: 'acceptEdits' })
            answerPermission(sid, item.token, 'allow')
          }}
        >
          Утвердить и принимать правки
        </button>
        <button className={`${btn} bg-surface2 hover:bg-line`} onClick={() => answerPermission(sid, item.token, 'allow')}>
          Утвердить
        </button>
      </div>
      <div className="flex gap-2">
        <input
          className="min-w-0 flex-1 rounded-md border border-line bg-transparent px-3 py-1.5 text-sm outline-none placeholder:text-faint focus:border-faint"
          placeholder="Что изменить в плане…"
          value={feedback}
          onChange={(e) => setFeedback(e.target.value)}
        />
        <button
          className={`${btn} text-muted hover:bg-surface2`}
          onClick={() => answerPermission(sid, item.token, 'deny', { message: feedback.trim() || 'Продолжай планирование' })}
        >
          Доработать
        </button>
      </div>
    </div>
  )
}

/** Запрос пришёл от субагента — показываем от какого. */
function FromAgent({ sid, agentId }: { sid: string; agentId: string }) {
  const node = useAgents((s) => findByAgentId(s.nodes[sid], agentId))
  return <div className="mt-0.5 text-xs text-accent">Просит субагент {node ? `${node.name}${node.description ? ` · ${node.description}` : ''}` : agentId}</div>
}

/** Токен разрешения ещё не доехал с сервера — отвечать нельзя, показывает только подпись. */
const WaitingNote = () => <div className="text-xs text-muted">Ожидание синхронизации разрешения</div>

export const PermissionCard = memo(function PermissionCard({ sid, item, cwd }: { sid: string; item: Perm; cwd: string | null }) {
  const [deny, setDeny] = useState(false)
  const [message, setMessage] = useState('')
  const conn = useStore((s) => s.conn)
  // Кеш истории хранит разрешения без токена и без соединения отвечать нельзя:
  // до восстановления токена или возврата WS кнопки скрыты.
  const waiting = !item.token || conn !== 'online'
  if (item.state !== 'pending') return <Resolved item={item} />

  const special = item.tool === 'AskUserQuestion' ? 'q' : item.tool === 'ExitPlanMode' ? 'plan' : null
  const title = special === 'q' ? 'Claude задаёт вопрос' : special === 'plan' ? 'План готов' : item.title || `Разрешить ${toolName(item.tool)}?`
  const isShell = item.tool === 'Bash' || item.tool === 'PowerShell'
  const showBody = !special && !(EDIT_TOOLS.has(item.tool) && item.tool_use_id)

  return (
    <div className="ml-[18px] rounded-xl border border-warn/40 bg-warn/[0.04] p-3.5 shadow-[0_0_0_1px_rgba(0,0,0,0.2)]">
      <div className="mb-2.5 flex items-start gap-2">
        <ShieldAlert size={17} className="mt-0.5 shrink-0 text-warn" />
        <div className="min-w-0">
          <div className="font-medium">{title}</div>
          {item.agent_id && <FromAgent sid={sid} agentId={item.agent_id} />}
          {item.description && !special && <div className="mt-0.5 text-sm text-muted"><LinkText text={item.description} /></div>}
          {item.reason && <div className="mt-0.5 text-xs text-faint">{item.reason}</div>}
        </div>
      </div>

      {special === 'q' && !waiting && <Questions sid={sid} item={item} />}
      {special === 'plan' && !waiting && <Plan sid={sid} item={item} />}
      {special !== null && waiting && <WaitingNote />}

      {!special && (
        <>
          {showBody && (
            <div className="mb-3">
              {isShell ? (
                <pre className="overflow-x-auto whitespace-pre-wrap break-all rounded-md border border-line/70 bg-code px-3 py-2 font-mono text-[12.5px] text-fg">
                  <span className="select-none text-accent">$ </span>
                  <LinkText text={String(item.input.command ?? '')} strict />
                </pre>
              ) : (
                <ToolBody item={{ name: item.tool, input: item.input }} compact />
              )}
              {!isShell && !EDIT_TOOLS.has(item.tool) && (
                <div className="mt-1 font-mono text-xs text-muted"><LinkText text={toolSummary(item.tool, item.input, cwd)} strict /></div>
              )}
            </div>
          )}
          {waiting ? (
            <WaitingNote />
          ) : !deny ? (
            <div className="flex flex-wrap gap-2">
              <button autoFocus className={`${btn} bg-accent text-on-accent hover:bg-accent-hi`} onClick={() => answerPermission(sid, item.token, 'allow')}>
                Разрешить
              </button>
              {item.can_always && (
                <button className={`${btn} bg-surface2 hover:bg-line`} onClick={() => answerPermission(sid, item.token, 'always')}>
                  Разрешать всегда
                </button>
              )}
              <button className={`${btn} text-bad hover:bg-bad/10`} onClick={() => setDeny(true)}>
                Запретить…
              </button>
            </div>
          ) : (
            <form
              className="flex gap-2"
              onSubmit={(e) => {
                e.preventDefault()
                answerPermission(sid, item.token, 'deny', { message: message.trim() || undefined })
              }}
            >
              <input
                autoFocus
                className="min-w-0 flex-1 rounded-md border border-line bg-transparent px-3 py-1.5 text-sm outline-none placeholder:text-faint focus:border-faint"
                placeholder="Что сделать иначе (необязательно)"
                value={message}
                onChange={(e) => setMessage(e.target.value)}
              />
              <button className={`${btn} bg-bad/90 text-black hover:bg-bad`}>Запретить</button>
            </form>
          )}
        </>
      )}
    </div>
  )
})
