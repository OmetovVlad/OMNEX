import { ImageOff } from '../lib/icons'
import { useLocalFile } from '../lib/local-file'
import { openGallery } from '../store'

/** Путь к файлу на ПК: D:\…, D:/…, /d/…, ~/… */
export const isLocalPath = (src: string) => /^([a-zA-Z]:[\\/]|\/[a-zA-Z]\/|~[\\/])/.test(src)

/** Картинка с ПК. download — путь для кнопки «Скачать» в просмотре. */
export function LocalImage({ src, alt, download }: { src: string; alt?: string; download?: string }) {
  const { url, error } = useLocalFile(src)

  if (error)
    return (
      <span className="inline-flex items-center gap-1.5 rounded-md border border-line px-2 py-1 text-xs text-faint">
        <ImageOff size={13} /> Не удалось загрузить: {alt || src}
      </span>
    )
  if (!url) return <span className="block h-40 w-full max-w-md animate-pulse rounded-lg bg-surface2" />
  return (
    <button type="button" onClick={() => openGallery([{ src: url, name: alt, path: download }])} className="block w-fit cursor-zoom-in">
      <img src={url} alt={alt} className="max-h-[70vh] max-w-full rounded-lg border border-line" />
    </button>
  )
}
