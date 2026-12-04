import { useState } from 'react'
import { previewUrl, themeColors, themeGlow, themeMode, type Palette, type ThemeManifest, type ThemeMode } from '../lib/marketplace'

type Look = { palette: Palette; islands?: boolean; glow?: string[] }

/** Схема интерфейса в цветах темы: меню, сообщения и акцентная кнопка; с островками — отдельные панели на фоне. */
export function ThemeMini({ palette: c, islands, glow = [] }: Look) {
  const lines = (
    <span className="flex flex-1 flex-col justify-end gap-1 p-1.5">
      <span className="ml-auto h-1.5 w-3/5 rounded-full" style={{ background: c.surface2 }} />
      <span className="h-1.5 w-4/5 rounded-full opacity-60" style={{ background: c.fg }} />
      <span className="h-2 w-5 rounded-full" style={{ background: c.accent }} />
    </span>
  )
  if (!islands) return (
    <span className="flex h-full w-full" style={{ background: c.bg }}>
      <span className="h-full w-[28%]" style={{ background: c.side }} />
      {lines}
    </span>
  )
  const canvas = c.canvas ?? c.side
  const background = glow.length
    ? `radial-gradient(70% 80% at 0% 0%, ${glow[0]}66, transparent 70%), radial-gradient(70% 80% at 100% 100%, ${glow[glow.length - 1]}55, transparent 70%), ${canvas}`
    : canvas
  return (
    <span className="flex h-full w-full gap-[3px] p-[3px]" style={{ background }}>
      <span className="h-full w-[26%] rounded-[4px]" style={{ background: c.side, border: `1px solid ${c.line}66` }} />
      <span className="flex flex-1 rounded-[4px]" style={{ background: c.bg, border: `1px solid ${c.line}66` }}>{lines}</span>
      <span className="h-full w-[7%] rounded-[4px]" style={{ background: c.side, border: `1px solid ${c.line}66` }} />
    </span>
  )
}

/** Миниатюра установленной или каталожной темы в нужном режиме. */
export function ManifestMini({ manifest, mode }: { manifest: ThemeManifest; mode: ThemeMode }) {
  const shown = themeMode(manifest, mode)
  const style = manifest.schema_version === 2 ? manifest.style : undefined
  return <ThemeMini palette={themeColors(manifest, shown)} islands={!!style?.islands} glow={themeGlow(manifest, shown)} />
}

/** Картинка из репозитория темы (поле preview); нет картинки или не загрузилась — схема в цветах темы. */
export function ThemeThumb({ repo, manifest, mode, commit }: { repo: string; manifest: ThemeManifest; mode: ThemeMode; commit?: string }) {
  const [failed, setFailed] = useState(false)
  if (!manifest.preview || failed) return <ManifestMini manifest={manifest} mode={mode} />
  return <img src={previewUrl(repo, manifest.preview, commit ?? 'HEAD')} alt="" loading="lazy" decoding="async"
    onError={() => setFailed(true)} className="h-full w-full object-cover object-left-top" />
}

/** Картинка темы крупно, для «Подробнее»: не загрузилась — блока нет (палитры ниже и так видны). */
export function ThemeShot({ repo, path, commit }: { repo: string; path: string; commit?: string }) {
  const [failed, setFailed] = useState(false)
  if (failed) return null
  return <div className="aspect-[16/10] overflow-hidden rounded-lg border border-line bg-surface">
    <img src={previewUrl(repo, path, commit ?? 'HEAD')} alt="Миниатюра темы" decoding="async" onError={() => setFailed(true)}
      className="h-full w-full object-cover object-left-top" />
  </div>
}
