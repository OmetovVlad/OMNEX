import { useEffect, useState } from 'react'
import { getToken } from '../api'

export function toWindows(src: string) {
  const m = src.match(/^\/([a-zA-Z])\/(.*)$/) // /d/Projects → D:/Projects
  return m ? `${m[1].toUpperCase()}:/${m[2]}` : src
}

/** Файл с ПК через API с авторизацией: в Telegram cookie нет, нужен заголовок. */
function fetchLocal(src: string, signal: AbortSignal): Promise<Blob> {
  const token = getToken()
  return fetch(`/api/file?path=${encodeURIComponent(toWindows(src))}`, {
    credentials: 'same-origin',
    signal,
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  }).then((r) => (r.ok ? r.blob() : Promise.reject(new Error(`HTTP ${r.status}`))))
}

/** Картинка, видео или аудио с ПК как blob-URL. src = null — пока не загружать. */
export function useLocalFile(src: string | null) {
  const [url, setUrl] = useState<string | null>(null)
  const [error, setError] = useState(false)

  useEffect(() => {
    setUrl(null)
    setError(false)
    if (!src) return
    let revoked: string | null = null
    const controller = new AbortController()
    fetchLocal(src, controller.signal)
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

  return { url, error }
}

/** Несколько файлов разом: большой слайд и миниатюра галереи используют один blob-URL.
 *  Значение: строка — URL, false — ошибка, нет ключа — ещё грузится. */
export function useLocalFiles(paths: string[]) {
  const key = paths.join('\n')
  // Ответы относятся к своему набору путей: смена набора сама «сбрасывает» результат.
  const [state, setState] = useState<{ key: string; urls: Record<string, string | false> }>({ key, urls: {} })

  useEffect(() => {
    const list = key ? key.split('\n') : []
    const controller = new AbortController()
    const created: string[] = []
    const put = (path: string, value: string | false) =>
      setState((prev) => ({ key, urls: { ...(prev.key === key ? prev.urls : {}), [path]: value } }))
    for (const path of list) {
      fetchLocal(path, controller.signal)
        .then((b) => {
          if (controller.signal.aborted) return
          const url = URL.createObjectURL(b)
          created.push(url)
          put(path, url)
        })
        .catch(() => { if (!controller.signal.aborted) put(path, false) })
    }
    return () => {
      controller.abort()
      created.forEach((url) => URL.revokeObjectURL(url))
    }
  }, [key])

  return state.key === key ? state.urls : {}
}
