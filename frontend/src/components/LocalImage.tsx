import { ImageOff } from '../lib/icons'
import { useEffect, useState } from 'react'
import { getToken } from '../api'
import { openLightbox } from '../store'

/** Путь к файлу на ПК: D:\…, D:/…, /d/…, ~/… */
export const isLocalPath = (src: string) => /^([a-zA-Z]:[\\/]|\/[a-zA-Z]\/|~[\\/])/.test(src)

function toWindows(src: string) {
  const m = src.match(/^\/([a-zA-Z])\/(.*)$/) // /d/Projects → D:/Projects
  return m ? `${m[1].toUpperCase()}:/${m[2]}` : src
}

/** Картинка с ПК: грузим через API с авторизацией (в Telegram cookie нет — нужен заголовок). */
export function LocalImage({ src, alt }: { src: string; alt?: string }) {
  const [url, setUrl] = useState<string | null>(null)
  const [error, setError] = useState(false)

  useEffect(() => {
    let revoked: string | null = null
    const controller = new AbortController()
    setUrl(null)
    setError(false)
    const token = getToken()
    fetch(`/api/file?path=${encodeURIComponent(toWindows(src))}`, {
      credentials: 'same-origin',
      signal: controller.signal,
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    })
      .then((r) => (r.ok ? r.blob() : Promise.reject()))
      .then((b) => {
        if (controller.signal.aborted) return
        revoked = URL.createObjectURL(b)
        setUrl(revoked)
      })
      .catch(() => { if (!controller.signal.aborted) setError(true) })
    return () => {
      controller.abort()
      if (revoked) URL.revokeObjectURL(revoked)
    }
  }, [src])

  if (error)
    return (
      <span className="inline-flex items-center gap-1.5 rounded-md border border-line px-2 py-1 text-xs text-faint">
        <ImageOff size={13} /> Не удалось загрузить: {alt || src}
      </span>
    )
  if (!url) return <span className="block h-40 w-full max-w-md animate-pulse rounded-lg bg-surface2" />
  return (
    <button type="button" onClick={() => openLightbox(url)} className="block w-fit cursor-zoom-in">
      <img src={url} alt={alt} className="max-h-[70vh] max-w-full rounded-lg border border-line" />
    </button>
  )
}
