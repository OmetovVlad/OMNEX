import { Monitor, Moon, Sun } from 'lucide-react'
import { useSyncExternalStore } from 'react'
import { getPref, setPref, subscribeTheme, type ThemePref } from '../lib/theme'

const OPTIONS: [ThemePref, typeof Sun, string][] = [
  ['system', Monitor, 'Как в системе'],
  ['light', Sun, 'Светлая'],
  ['dark', Moon, 'Тёмная'],
]

/** Переключатель темы: как в системе / светлая / тёмная. */
export function ThemeSwitch() {
  const pref = useSyncExternalStore(subscribeTheme, getPref)
  return (
    <div className="flex items-center gap-0.5 rounded-[9px] border border-line/70 bg-bg p-[2px]" role="radiogroup" aria-label="Тема">
      {OPTIONS.map(([value, Icon, label]) => (
        <button
          key={value}
          role="radio"
          aria-checked={pref === value}
          title={label}
          onClick={() => setPref(value)}
          className={`flex h-6 w-7 items-center justify-center rounded-[6px] transition-colors ${pref === value ? 'bg-surface2 text-fg ring-1 ring-line' : 'text-faint hover:text-fg'}`}
        >
          <Icon size={13} />
        </button>
      ))}
    </div>
  )
}
