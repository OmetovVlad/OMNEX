import { create } from 'zustand'
import { api } from './api'
import { openWindow } from './lib/windows'

/** Версия этой сборки интерфейса (vite.config.ts). Сервер сообщает свою — при расхождении вкладка перезагружается. */
declare const __BUILD_ID__: string
export const BUILD_ID = typeof __BUILD_ID__ === 'string' ? __BUILD_ID__ : 'dev'

export type UpdateCommit = { sha: string; title: string; author: string; date: string }
export type UpdateStatus = {
  state: 'idle' | 'checking' | 'updating' | 'restarting' | 'error'
  step: string | null
  error: string | null
  log: string
  current: { sha: string | null; short: string | null; date: string | null; branch: string | null; git: boolean }
  latest: { sha: string | null; short: string | null; behind: number | null; ahead: number; commits: UpdateCommit[]; zip: boolean } | null
  available: boolean
  checked: number | null
  enabled: boolean
  build: string | null
  repo: string | null
}

export const useUpdate = create<{ status: UpdateStatus | null }>(() => ({ status: null }))

const RELOADED_KEY = 'reloadedForBuild'
const UPDATED_KEY = 'omnexUpdated'
const SEEN_KEY = 'updateSeen'

let reloading = false
const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))
const isUpdating = (status: UpdateStatus | null) => status?.state === 'updating' || status?.state === 'restarting'

/**
 * Проверяем доступность сервера перед перезагрузкой: во время перезапуска Telegram Mini App
 * может открыть страницу с ошибкой соединения.
 */
async function reloadWhenReady(updated: boolean) {
  for (let attempt = 0; attempt < 300; attempt++) {
    if (!isUpdating(useUpdate.getState().status)) {
      try {
        const res = await fetch('/api/health', { cache: 'no-store' })
        const health = res.ok ? await res.json() : null
        if (health?.ok && !health.updating) {
          const build = health.build
          const newBuild = !!build && build !== BUILD_ID && sessionStorage.getItem(RELOADED_KEY) !== build
          if (updated || newBuild) {
            if (newBuild) sessionStorage.setItem(RELOADED_KEY, build)
            if (updated) sessionStorage.setItem(UPDATED_KEY, '1')
            location.reload()
            return
          }
          break
        }
      } catch { /* сервер ещё перезапускается */ }
    }
    await sleep(1000)
  }
  reloading = false
}

/** Обрабатываем статусы в порядке доставки по WebSocket. */
export function applyUpdateStatus(status: UpdateStatus): 'available' | 'updated' | null {
  const previous = useUpdate.getState().status
  useUpdate.setState({ status })
  if (isUpdating(status)) return null
  const updated = status.state !== 'error' && previous !== null &&
    status.current.sha !== null && status.current.sha !== previous.current.sha
  const newBuild = status.build && status.build !== BUILD_ID && sessionStorage.getItem(RELOADED_KEY) !== status.build
  if (import.meta.env.PROD && (updated || newBuild)) {
    if (!reloading) {
      reloading = true
      void reloadWhenReady(updated)
    }
    return null
  }
  if (updated || sessionStorage.getItem(UPDATED_KEY) === '1') {
    sessionStorage.removeItem(UPDATED_KEY)
    return 'updated'
  }
  const sha = status.latest?.sha
  if (!status.available || !sha || status.state !== 'idle' || localStorage.getItem(SEEN_KEY) === sha) return null
  localStorage.setItem(SEEN_KEY, sha)
  return 'available'
}

export const openUpdate = () => openWindow('update')
export const checkForUpdate = () => api<UpdateStatus>('/api/update/check', { method: 'POST' })
export const startUpdate = () => api<UpdateStatus>('/api/update/apply', { method: 'POST' })
