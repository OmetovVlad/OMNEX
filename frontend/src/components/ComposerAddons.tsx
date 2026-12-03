import { Package } from 'lucide-react'
import { useRef, useState } from 'react'
import { useMarketplace } from '../lib/marketplace'
import { useAddons } from '../lib/addons'
import { Dropdown, MenuItem } from './Dropdown'

export function ComposerAddons({ onInsert }: { onInsert: (text: string) => void }) {
  const installed = useMarketplace((state) => state.installed)
  const server = useAddons((state) => state.list)
  const addons = [
    ...installed.flatMap((entry) => entry.manifest.type === 'addon' ? [{ repo: entry.repo, ...entry.manifest }] : []),
    ...server.filter((entry) => entry.manifest.actions.length).map((entry) => ({ repo: entry.repo, ...entry.manifest })),
  ]
  const [open, setOpen] = useState(false)
  const trigger = useRef<HTMLButtonElement>(null)
  if (!addons.length) return null
  return <>
    <button ref={trigger} type="button" title="Шаблоны аддонов" aria-label="Шаблоны аддонов"
      aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen(!open)}
      className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-muted hover:bg-surface2 hover:text-fg md:h-7 md:w-7 ${open ? 'bg-surface2 text-fg' : ''}`}>
      <Package size={16} />
    </button>
    {open && <Dropdown anchor={trigger} onClose={() => setOpen(false)} side="top" width={300} title="Шаблоны аддонов">
      {addons.flatMap((addon) => addon.actions.map((action, index) => <MenuItem key={`${addon.repo}:${index}`} label={action.label} hint={addon.name}
        onClick={() => { setOpen(false); onInsert(action.text) }} />))}
    </Dropdown>}
  </>
}
