import { useState } from 'react'
import { login, useStore } from '../store'

export function Login() {
  const totp = useStore((s) => s.totp)
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [code, setCode] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const input = 'w-full h-11 rounded-xl border border-line bg-surface px-3.5 text-[15px] outline-none placeholder:text-faint focus:border-faint'

  return (
    <div className="flex min-h-full items-center justify-center p-4">
      <form
        className="w-full max-w-sm space-y-3"
        onSubmit={async (e) => {
          e.preventDefault()
          setBusy(true)
          setError('')
          try {
            await login(username, password, code)
          } catch (err: any) {
            setError(err.message)
            setCode('')
          } finally {
            setBusy(false)
          }
        }}
      >
        <div className="mb-5 text-center">
          <img src="/logo.png" alt="" width={56} height={56} className="mx-auto size-14" draggable={false} />
          <h1 className="mt-4 font-brand text-[15px] font-semibold tracking-[0.24em]">OMNEX</h1>
          <p className="hero-title mt-3 !text-[34px]">All intelligence.<br /><span className="dim">One place.</span></p>
          <p className="mt-3 text-[14px] leading-relaxed text-muted text-balance">One workspace for every AI. One context across every device.</p>
        </div>
        <input className={input} placeholder="Логин" autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} />
        <input className={input} placeholder="Пароль" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
        {totp && (
          <input
            className={`${input} text-center font-mono tracking-[0.4em]`}
            placeholder="Код 2FA"
            inputMode="numeric"
            autoComplete="one-time-code"
            maxLength={6}
            value={code}
            onChange={(e) => setCode(e.target.value.replace(/\D/g, ''))}
          />
        )}
        {error && <div className="text-sm text-bad">{error}</div>}
        <button
          disabled={busy || !username || !password || (totp && code.length !== 6)}
          className="!mt-5 h-11 w-full rounded-full bg-accent font-medium text-on-accent transition-colors hover:bg-accent-hi disabled:opacity-50"
        >
          {busy ? 'Вход…' : 'Войти'}
        </button>
      </form>
    </div>
  )
}
