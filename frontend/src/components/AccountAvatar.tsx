/** Круглый аватар аккаунта: первая буква имени или почты. */
export function AccountAvatar({ name, size = 28 }: { name: string; size?: number }) {
  const letter = (name.match(/[\p{L}\p{N}]/u)?.[0] || '?').toUpperCase()
  return (
    <span aria-hidden="true" style={{ width: size, height: size, fontSize: Math.round(size * 0.45) }}
      className="flex shrink-0 items-center justify-center rounded-full border border-line bg-surface2 font-semibold text-fg">
      {letter}
    </span>
  )
}
