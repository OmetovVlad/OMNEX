import { Icon, THEME_ICON_IDS } from '../lib/icons'
import { supportsMode, themeColors, type ThemeAssets, type ThemeManifest } from '../lib/marketplace'
import { toIconData } from '../lib/theme-icons'
import { parseLayout, type LayoutSlot } from '../lib/theme-layout'

const SLOT_LABEL: Record<LayoutSlot, string> = { sidebar: 'Меню', main: 'Чат', panel: 'Панель', rail: 'Кнопки' }
const FONT_LABEL = { sans: 'Текст', mono: 'Код', brand: 'Логотип' } as const
const DENSITY_LABEL = { compact: 'компактно', default: '', comfortable: 'просторно' } as const
const MODE_LABEL = { light: 'Светлая', dark: 'Тёмная' } as const

/** Схема раскладки темы: области в тех же пропорциях, main — шире. */
function LayoutMap({ areas, colors }: { areas: string[]; colors: ReturnType<typeof themeColors> }) {
  const layout = parseLayout(areas)
  if (!layout) return null
  const scale = (tracks: string) => tracks.replaceAll('minmax(0, 1fr)', '4fr').replaceAll('auto', '1fr')
  return <div aria-label="Схема раскладки" role="img" className="grid h-24 w-full max-w-xs gap-0.5 overflow-hidden rounded-md border p-0.5"
    style={{ gridTemplateAreas: layout.areas, gridTemplateColumns: scale(layout.columns), gridTemplateRows: scale(layout.rows), borderColor: colors.line, background: colors.line }}>
    {(['sidebar', 'main', 'panel', 'rail'] as const).map((slot) => <span key={slot} style={{ gridArea: slot, background: slot === 'main' ? colors.bg : slot === 'panel' ? colors.surface : colors.side, color: colors.muted }}
      className="flex min-w-0 items-center justify-center overflow-hidden text-[10px]">{SLOT_LABEL[slot]}</span>)}
  </div>
}

export function ThemePreview({ manifest, assets }: { manifest: ThemeManifest; assets?: ThemeAssets }) {
  const colors = themeColors(manifest)
  const v2 = manifest.schema_version === 2 ? manifest : undefined
  const icons = Object.entries(assets?.icons ?? {}).flatMap(([id, icon]) => {
    const data = toIconData(id, icon)
    return data ? [data] : []
  })
  const replaced = icons.filter((icon) => THEME_ICON_IDS.includes(icon.name)).length
  const style = v2?.style
  const styleParts = style ? [
    style.radius !== 1 && (style.radius === 0 ? 'без скруглений' : `скругления ×${style.radius}`),
    !style.pills && 'кнопки без «таблеток»',
    style.shadows === 'flat' && 'без теней',
    DENSITY_LABEL[style.density],
    style.islands && (style.islands.split ? 'панели-«bento»' : 'панели-островки'),
    style.islands?.glass && 'стекло',
    !!style.glow?.length && 'свечение фона',
  ].filter(Boolean) : []
  const fonts = Object.entries(v2?.fonts ?? {}).flatMap(([slot, font]) => font
    ? [`${FONT_LABEL[slot as keyof typeof FONT_LABEL]}: ${font.family[0] ?? 'свой шрифт'}${font.file ? ' (файл темы)' : ''}`] : [])

  // Основа первой: в её цветах вся карточка предпросмотра.
  const modes = ([manifest.base, manifest.base === 'dark' ? 'light' : 'dark'] as const).filter((mode) => supportsMode(manifest, mode))
  const summary = modes.length === 2 ? 'светлая и тёмная' : manifest.base === 'dark' ? 'только тёмная' : 'только светлая'
  return <div className="space-y-3 rounded-lg border p-4" style={{ backgroundColor: colors.bg, color: colors.fg, borderColor: colors.line }}>
    <p className="text-sm font-medium">Предпросмотр · {summary}{v2 && !v2.colors && !v2.variants ? ', палитры OMNEX' : ''}</p>
    {modes.map((mode) => {
      const palette = themeColors(manifest, mode)
      return <div key={mode} className="flex flex-wrap items-center gap-2 rounded-md border p-2" style={{ backgroundColor: palette.bg, borderColor: palette.line }}>
        <span className="w-16 text-xs" style={{ color: palette.muted }}>{MODE_LABEL[mode]}</span>
        {(['side', 'surface', 'surface2', 'muted', 'accent'] as const).map((key) => (
          <span key={key} title={key} className="size-6 rounded-full border" style={{ backgroundColor: palette[key], borderColor: palette.line }} />
        ))}
        <span className="rounded-md px-2 py-1 text-xs" style={{ backgroundColor: palette.accent, color: palette['on-accent'] }}>Акцент</span>
      </div>
    })}
    {v2?.layout && <div className="space-y-1.5">
      <LayoutMap areas={v2.layout.areas} colors={colors} />
      <p className="text-xs" style={{ color: colors.muted }}>Своя раскладка — на экранах от 1024 px. На телефоне и узком окне остаётся стандартная.</p>
    </div>}
    {icons.length > 0 && <div className="space-y-1.5">
      <div className="flex flex-wrap gap-2" aria-label="Иконки темы">
        {icons.slice(0, 16).map((icon) => <span key={icon.name} title={icon.name}><Icon icon={icon} size={18} /></span>)}
      </div>
      <p className="text-xs" style={{ color: colors.muted }}>Иконок в теме: {icons.length}, заменит в Omnex: {replaced}. Остальные останутся стандартными.</p>
    </div>}
    {(styleParts.length > 0 || fonts.length > 0) && <ul className="space-y-0.5 text-xs" style={{ color: colors.muted }}>
      {styleParts.length > 0 && <li>Стиль: {styleParts.join(', ')}</li>}
      {fonts.map((line) => <li key={line}>{line}</li>)}
    </ul>}
  </div>
}
