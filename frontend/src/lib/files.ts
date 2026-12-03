import { ApiError, api, getToken } from '../api'
import { tg } from './telegram'

export type Uploaded = { path: string; name: string; size: number }

export function sessionFiles(sid: string): Uploaded[] {
  try {
    const value = JSON.parse(sessionStorage.getItem(`draft-files:${sid}`) || '[]')
    return Array.isArray(value) ? value.filter((f) => f && typeof f.path === 'string' && typeof f.name === 'string' && typeof f.size === 'number').slice(0, 20) : []
  } catch { return [] }
}

export function saveSessionFiles(sid: string, files: Uploaded[]) {
  if (files.length) sessionStorage.setItem(`draft-files:${sid}`, JSON.stringify(files))
  else sessionStorage.removeItem(`draft-files:${sid}`)
}

export function fileSize(n: number): string {
  if (n < 1024) return `${n} Б`
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(1)} КБ`
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} МБ`
  return `${(n / 1024 ** 3).toFixed(1)} ГБ`
}

export const MAX_UPLOAD = 50 * 1024 * 1024

/** Загружает файл на ПК (backend/data/uploads), Claude получит путь к нему. */
export async function uploadFile(file: File): Promise<Uploaded> {
  if (file.size > MAX_UPLOAD) throw new Error(`${file.name}: больше 50 МБ`)
  const token = getToken()
  const res = await fetch(`/api/upload?name=${encodeURIComponent(file.name)}`, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/octet-stream', ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    body: file,
  })
  const data = await res.json().catch(() => null)
  if (!res.ok) throw new ApiError(res.status, data?.detail || `Ошибка загрузки ${res.status}`)
  return data as Uploaded
}

/** Скачивание файла с ПК. В Telegram — через внешний браузер (во встроенном окне скачивание не работает). */
export async function downloadFile(path: string): Promise<void> {
  const { url, name } = await api<{ url: string; name: string }>(`/api/download/link?path=${encodeURIComponent(path)}`)
  const abs = location.origin + url
  if (tg) {
    ;(tg as any).openLink(abs)
    return
  }
  const a = document.createElement('a')
  a.href = abs
  a.download = name
  document.body.appendChild(a)
  a.click()
  a.remove()
}

/** Блок вложений, который бэкенд дописывает в сообщение: «📎 Вложения (файлы на ПК):» и строки «- имя — путь (размер)». */
export const ATTACH_MARK = '📎 Вложения (файлы на ПК):'

export function splitAttachments(text: string): { text: string; files: { name: string; path: string; size: string }[] } {
  const i = text.indexOf(ATTACH_MARK)
  if (i < 0) return { text, files: [] }
  const files = text
    .slice(i + ATTACH_MARK.length)
    .split('\n')
    .map((l) => l.trim())
    .filter((l) => l.startsWith('- '))
    .map((l) => {
      const m = l.slice(2).match(/^(.*) — (.*) \(([^)]*)\)$/)
      return m ? { name: m[1], path: m[2], size: m[3] } : { name: l.slice(2), path: '', size: '' }
    })
  return { text: text.slice(0, i).trimEnd(), files }
}
