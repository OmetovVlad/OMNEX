import { Bot } from '../lib/icons'

/** Чат закончил ход, но его субагенты ещё работают: ответ продолжится, когда они закончат. */
export function AwaitingBadge({ label = 'Ждёт субагента' }: { label?: string }) {
  return (
    <span role="img" aria-label={label} title={label} className="inline-flex shrink-0 animate-pulse text-busy motion-reduce:animate-none">
      <Bot size={13} aria-hidden="true" />
    </span>
  )
}
