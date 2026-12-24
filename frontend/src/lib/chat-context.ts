import { createContext, useContext } from 'react'
import { api } from '../api'
import { openFiles, toast, useStore } from '../store'
import type { Item } from '../types'
import { pathKey } from './explorer'

/** Чат, внутри которого показан текст: относительные пути в нём считаем от его папки. */
export type ChatPlace = { sid: string; cwd: string | null }
export const ChatContext = createContext<ChatPlace | null>(null)
export const useChatPlace = () => useContext(ChatContext)

const isAbsolute = (path: string) => /^(?:[a-z]:[\\/]|~[\\/]|[\\/])/i.test(path)

/** Полные пути файлов, которые агент открывал в этом чате и которые заканчиваются на path; свежие — первыми. */
export function knownPaths(items: Item[], path: string): string[] {
  // регистр не важен: точный путь всё равно проверит сервер
  const suffix = `/${pathKey(path.replace(/^(?:\.\.?[\\/])+/, ''))}`.toLowerCase()
  const found = new Set<string>()
  for (let i = items.length - 1; i >= 0; i--) {
    const item = items[i]
    const file = item.kind === 'tool' ? item.input?.file_path : null
    if (typeof file === 'string' && isAbsolute(file) && pathKey(file).toLowerCase().endsWith(suffix)) found.add(file)
  }
  return [...found]
}

/**
 * Открывает в проводнике путь из ответа агента. Агенты часто пишут путь не от папки чата,
 * а от подпапки, поэтому ищем и среди файлов, которые они уже открывали.
 */
export async function openChatPath(path: string, place: ChatPlace | null) {
  if (isAbsolute(path)) return openFiles(path)
  const items = place ? useStore.getState().views[place.sid]?.items || [] : []
  const candidates = [...(place?.cwd ? [`${place.cwd.replace(/[\\/]+$/, '')}/${path}`] : []), ...knownPaths(items, path).slice(0, 3)]
  for (const candidate of candidates) {
    try {
      const found = await api<{ path: string }>(`/api/fs/resolve?path=${encodeURIComponent(candidate)}`)
      return openFiles(found.path)
    } catch { /* пробуем следующий */ }
  }
  toast(`Файл не найден: ${path}`)
}
