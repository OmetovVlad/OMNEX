import type { SessionInfo } from '../types'
import { sessionFiles } from './files'

export type Draft = Pick<SessionInfo, 'cwd' | 'folder' | 'projectId' | 'engine' | 'accounts' | 'updated' | 'title'> & { sent?: boolean }

const DRAFTS_KEY = 'chatDrafts:v2'

export function draftTitle(text: string, attachments: boolean) {
  return text.replace(/\s+/g, ' ').trim().slice(0, 100) || (attachments ? 'Вложения' : '')
}

// Индекс живёт в той же вкладке, что и текст с файлами. Старый общий индекс содержал
// только рабочие папки, в том числе от давно закрытых пустых чатов.
export function loadDrafts(): Record<string, Draft> {
  const drafts: Record<string, Draft> = {}
  try {
    const saved = JSON.parse(sessionStorage.getItem(DRAFTS_KEY) ?? localStorage.getItem('drafts') ?? '{}')
    for (const [id, value] of Object.entries(saved)) {
      const title = draftTitle(sessionStorage.getItem(`draft:${id}`) || '', sessionFiles(id).length > 0)
      if (!title && location.hash !== `#/s/${id}`) continue
      if (typeof value === 'string') {
        // У чатов без папки в cwd хранится служебный путь chats/<id>, у старых — workspaces/<id>.
        const path = value.replace(/\\/g, '/')
        const workspace = path.endsWith(`/chats/${id}`) || path.endsWith(`/workspaces/${id}`)
        drafts[id] = { cwd: value, folder: workspace ? null : value, title, updated: Date.now() }
      } else if (value && typeof value === 'object') {
        const { cwd, folder, projectId, engine, accounts, updated } = value as Partial<Draft>
        if (typeof cwd === 'string') drafts[id] = { cwd, folder, projectId, engine, accounts, updated: updated ?? 0, title }
      }
    }
  } catch { /* Повреждённый индекс не должен мешать открытию чатов. */ }
  return drafts
}

export function saveDrafts(drafts: Record<string, Draft>) {
  try {
    // Текст уже сохраняет Composer. Отправленные сообщения восстановит сервер.
    const entries = Object.entries(drafts).map(([id, { cwd, folder, projectId, engine, accounts, updated }]) =>
      [id, { cwd, folder, projectId, engine, accounts, updated }])
    sessionStorage.setItem(DRAFTS_KEY, JSON.stringify(Object.fromEntries(entries)))
  } catch { /* Без хранилища переключение чатов работает до перезагрузки. */ }
}
