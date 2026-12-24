import { create } from 'zustand'
import { api } from './api'
import { ENGINES } from './lib/sessions'
import { openWindow, useWindows } from './lib/windows'
import type { Engine } from './types'

/** Версия этой сборки интерфейса (vite.config.ts). Сервер сообщает свою — при расхождении вкладка перезагружается. */
declare const __BUILD_ID__: string
export const BUILD_ID = typeof __BUILD_ID__ === 'string' ? __BUILD_ID__ : 'dev'

export type UpdateCommit = { sha: string; title: string; author: string; date: string }
export type UpdateTarget = 'omnex' | Engine
export const CLI_NAMES = { codex: 'Codex CLI', claude: 'Claude Code' }
export type CliRelease = { current: string | null; latest: string | null; available: boolean; error: string | null }
export type UpdateStatus = {
  state: 'idle' | 'checking' | 'updating' | 'restarting' | 'error'
  target?: UpdateTarget
  cli?: Partial<Record<Engine, CliRelease>>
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

type Release = { id: UpdateTarget; name: string; version: string }
export const useUpdate = create<{ status: UpdateStatus | null; notice: Release[] }>(() => ({ status: null, notice: [] }))

const RELOADED_KEY = 'reloadedForBuild'
const UPDATED_KEY = 'omnexUpdated'
const SEEN_KEY = 'updateSeen'

let reloading = false
const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))
export const isUpdating = (status: UpdateStatus | null) => status?.state === 'updating' || status?.state === 'restarting'

export function availableReleases(status: UpdateStatus | null) {
  const releases: Release[] = []
  if (status?.available && status.latest?.sha) releases.push({ id: 'omnex', name: 'OMNEX', version: status.latest.sha })
  for (const id of ENGINES) {
    const cli = status?.cli?.[id]
    if (cli?.available && cli.latest) releases.push({ id, name: CLI_NAMES[id], version: cli.latest })
  }
  return releases
}

export function dismissUpdate() {
  useUpdate.setState({ notice: [] })
}

function announceReleases(status: UpdateStatus) {
  const visible = useUpdate.getState().notice
  const notice = availableReleases(status).filter(({ id, version }) => {
    const key = id === 'omnex' ? SEEN_KEY : `${SEEN_KEY}:${id}`
    if (localStorage.getItem(key) === version) return visible.some((r) => r.id === id && r.version === version)
    localStorage.setItem(key, version)
    return true
  })
  if (useWindows.getState().open.update) return
  if (notice.length !== visible.length || notice.some((item, i) => item.version !== visible[i].version || item.id !== visible[i].id)) {
    useUpdate.setState({ notice })
  }
}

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
export function applyUpdateStatus(status: UpdateStatus): string | null {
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
  if (status.state === 'idle') announceReleases(status)
  if (updated || sessionStorage.getItem(UPDATED_KEY) === '1') {
    sessionStorage.removeItem(UPDATED_KEY)
    return 'OMNEX обновлён'
  }
  const target = previous?.target
  if (previous?.state === 'updating' && target && target !== 'omnex') {
    const release = status.cli?.[target]
    if (release?.error) return `${CLI_NAMES[target]} · ${release.error}`
    if (release?.current && !release.available) return `${CLI_NAMES[target]} обновлён до ${release.current}`
  }
  return null
}

export function openUpdate() {
  dismissUpdate()
  openWindow('update')
}
export const checkForUpdate = () => api<UpdateStatus>('/api/update/check', { method: 'POST' })
export const startUpdate = (target: UpdateTarget) =>
  api<UpdateStatus>(target === 'omnex' ? '/api/update/apply' : `/api/update/apply?target=${target}`, { method: 'POST' })
