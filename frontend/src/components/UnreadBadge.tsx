export function UnreadBadge({ className = '', label = 'Непрочитанный ответ' }: { className?: string; label?: string }) {
  return <span role="img" aria-label={label} title={label} className={`inline-block h-2 w-2 shrink-0 rounded-full bg-accent ${className}`} />
}
