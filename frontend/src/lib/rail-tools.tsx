import { Building2, Gauge, GitBranch, Globe, ListTree, Monitor, Server, Terminal } from './icons'
import { useMemo, type ReactNode } from 'react'
import { AddonIcon } from '../components/AddonIcon'
import { useStore } from '../store'
import { addonTool, useAddons, type ServerAddon } from './addons'
import { ARGUS_TOOL, useArgusWidget } from './argus'
import { inTelegram } from './telegram'

/** Встроенные инструменты правой панели в порядке по умолчанию. */
export const TOOLS = [
  { id: 'browser', label: 'Браузер', icon: Globe, panel: 'Панель браузера', width: 'Ширина панели браузера' },
  { id: 'files', label: 'Рабочий ПК', icon: Monitor, panel: 'Панель файлов', width: 'Ширина панели файлов' },
  { id: 'git', label: 'Git', icon: GitBranch, panel: 'Панель git', width: 'Ширина панели git' },
  { id: 'services', label: 'Службы', icon: Server, panel: 'Панель служб', width: 'Ширина панели служб' },
  { id: 'terminal', label: 'Терминал', icon: Terminal, panel: 'Терминал сервера', width: 'Ширина терминала' },
  { id: 'agents', label: 'Задачи сессии', icon: ListTree, panel: 'Панель задач сессии', width: 'Ширина панели задач' },
  { id: 'office', label: 'Офис агентов', icon: Building2, panel: 'Панель офиса агентов', width: 'Ширина панели офиса' },
] as const

export type RailTool = { id: string; label: string; icon: ReactNode; addon?: ServerAddon }

/** Виджет Argus — встроенная интеграция из маркетплейса; кнопка есть, только когда её включили. */
export const ARGUS_RAIL = { id: ARGUS_TOOL, label: 'Argus', panel: 'Панель Argus', width: 'Ширина панели Argus' } as const

/** Кнопки панели инструментов в порядке по умолчанию: встроенные, затем Argus и аддоны с панелью. */
export function useRailTools(): RailTool[] {
  const terminal = useStore((s) => inTelegram ? s.meta?.terminal_telegram : s.meta?.terminal)
  const addons = useAddons((s) => s.list)
  const argus = useArgusWidget()
  return useMemo(() => [
    ...TOOLS.filter((t) => terminal || t.id !== 'terminal').map(({ id, label, icon: Icon }) => ({ id, label, icon: <Icon size={19} strokeWidth={1.7} /> })),
    ...(argus ? [{ id: ARGUS_RAIL.id, label: ARGUS_RAIL.label, icon: <Gauge size={19} strokeWidth={1.7} /> }] : []),
    ...addons.filter((a) => a.manifest.panel).map((a) => ({ id: addonTool(a.repo), label: a.manifest.panel!.title, icon: <AddonIcon addon={a} />, addon: a })),
  ], [terminal, addons, argus])
}
