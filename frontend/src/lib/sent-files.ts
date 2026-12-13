import type { ToolResult } from '../types'

/** Инструмент, которым агент присылает файлы в чат (backend/app/chat_files_mcp.py). */
export const SEND_FILES = 'mcp__webapp_chat__send_files'

export type SentFile = { name: string; path: string; size: number; kind: 'image' | 'video' | 'audio' | 'file'; source?: string }

const KINDS = new Set(['image', 'video', 'audio', 'file'])

/** Ответ бэкенда: {"status": "sent", "files": [...], "caption"?}. null — файлов нет или ответ не разобрать. */
export function sentFiles(result: ToolResult | null): { files: SentFile[]; caption: string } | null {
  if (!result || result.is_error) return null
  try {
    const data = JSON.parse(result.text)
    const files: SentFile[] = (Array.isArray(data?.files) ? data.files : [])
      .filter((f: any) => f && typeof f.path === 'string' && f.path && typeof f.name === 'string')
      .map((f: any) => ({
        name: f.name, path: f.path, size: Number(f.size) || 0,
        kind: KINDS.has(f.kind) ? f.kind : 'file',
        source: typeof f.source === 'string' ? f.source : undefined,
      }))
    return files.length ? { files, caption: typeof data.caption === 'string' ? data.caption : '' } : null
  } catch {
    return null
  }
}

/** Текст ошибки: мост отдаёт {"error": "..."}, CLI может прислать просто строку. */
export function sendError(result: ToolResult): string {
  try {
    const data = JSON.parse(result.text)
    if (typeof data?.error === 'string' && data.error) return data.error
  } catch { /* не JSON */ }
  return result.text.trim() || 'неизвестная ошибка'
}
