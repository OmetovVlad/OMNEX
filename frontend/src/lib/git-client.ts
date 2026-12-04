import { create } from 'zustand'
import { openWindow } from './windows'

/** Какой репозиторий открыть в окне Git-клиента: nonce меняется при каждом явном открытии. */
export const useGitClient = create<{ root: string | null; nonce: number }>(() => ({ root: null, nonce: 0 }))

export function openGitClient(root?: string | null) {
  if (root) useGitClient.setState((s) => ({ root, nonce: s.nonce + 1 }))
  openWindow('git')
}
