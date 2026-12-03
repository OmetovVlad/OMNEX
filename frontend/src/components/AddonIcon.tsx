import { Package } from 'lucide-react'
import type { ServerAddon } from '../lib/addons'

/** SVG аддона рисуется маской — цветом текущей темы, как иконки lucide. Скрипты в маске не выполняются. */
export function AddonIcon({ addon, size = 19 }: { addon: Pick<ServerAddon, 'icon'>; size?: number }) {
  if (!addon.icon) return <Package size={size} strokeWidth={1.7} />
  const mask = `url("${addon.icon}") center / contain no-repeat`
  return <span aria-hidden="true" className="inline-block shrink-0 bg-current"
    style={{ width: size, height: size, mask, WebkitMask: mask }} />
}
