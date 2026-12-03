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

/**
 * Сервер раздаёт другую сборку — перезагружаем страницу сами (в Telegram Mini App это особенно неудобно делать
 * вручную). Черновики сообщений лежат в sessionStorage/localStorage и переживают перезагрузку.
 * Только в собранном интерфейсе: у dev-сервера своя версия.
 */
export function checkBuild(server: string | null | undefined): boolean {
  if (reloading) return true
  if (!import.meta.env.PROD || !server || server === BUILD_ID) return false
  if (sessionStorage.getItem(RELOADED_KEY) === server) return false // уже перезагружались ради неё — не зацикливаемся
  reloading = true
  void reloadWhenReady()
  return true
}

let reloading = false
const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))

/**
 * Перезагружаемся, только когда сервер точно на связи: во время перезапуска страница открылась бы с ошибкой
 * соединения — в Telegram Mini App её не обновить жестом.
 */
async function reloadWhenReady() {
  for (let attempt = 0; attempt < 300; attempt++) {
    const state = useUpdate.getState().status?.state
    if (state !== 'updating' && state !== 'restarting') {
      try {
        const res = await fetch('/api/health', { cache: 'no-store' })
        const build = res.ok ? (await res.json())?.build : null
        if (build && build !== BUILD_ID) {
          sessionStorage.setItem(RELOADED_KEY, build)
          location.reload()
          return
        }
        if (build === BUILD_ID) break // сборку вернули обратно — перезагрузка не нужна
      } catch { /* сервер ещё перезапускается */ }
    }
    await sleep(1000)
  }
  reloading = false
}

/** Страница только что загрузилась после обновления — сказать «OMNEX обновлён» один раз. */
export function takeJustUpdated(): boolean {
  if (useUpdate.getState().status || sessionStorage.getItem(UPDATED_KEY) !== '1') return false
  sessionStorage.removeItem(UPDATED_KEY)
  return true
}

/**
 * Новое состояние с сервера. 'available' — о новой версии стоит сказать (один раз на версию),
 * 'updated' — обновление закончилось без перезагрузки страницы (менялся только сервер).
 */
export function applyUpdateStatus(status: UpdateStatus): 'available' | 'updated' | null {
  const previous = useUpdate.getState().status?.state
  useUpdate.setState({ status })
  if (status.state === 'updating' || status.state === 'restarting') sessionStorage.setItem(UPDATED_KEY, '1')
  else if (status.state === 'error') sessionStorage.removeItem(UPDATED_KEY)
  if (checkBuild(status.build)) return null
  if (status.state === 'idle' && (previous === 'updating' || previous === 'restarting')) {
    sessionStorage.removeItem(UPDATED_KEY)
    return 'updated'
  }
  const sha = status.latest?.sha
  if (!status.available || !sha || status.state !== 'idle' || localStorage.getItem(SEEN_KEY) === sha) return null
  localStorage.setItem(SEEN_KEY, sha)
  return 'available'
}

export const openUpdate = () => openWindow('update')
export const checkForUpdate = () => api<UpdateStatus>('/api/update/check', { method: 'POST' }).then((status) => { applyUpdateStatus(status) })
export const startUpdate = () => api<UpdateStatus>('/api/update/apply', { method: 'POST' }).then((status) => { applyUpdateStatus(status) })
