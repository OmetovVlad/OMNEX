import { X } from '../lib/icons'
import { useEffect } from 'react'
import { closeLightbox, useStore } from '../store'

/** Просмотр картинки поверх страницы: закрывается крестиком, тапом по фону, Esc или «Назад» в Telegram. */
export function Lightbox() {
  const src = useStore((s) => s.lightbox)
  useEffect(() => {
    if (!src) return
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && closeLightbox()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [src])
  if (!src) return null
  return (
    <div className="fade-in fixed inset-0 z-[60] flex items-center justify-center bg-black/90 p-3 backdrop-blur-sm" onClick={closeLightbox}>
      <button
        title="Закрыть"
        onClick={closeLightbox}
        className="absolute top-3 right-3 z-10 flex h-10 w-10 items-center justify-center rounded-full bg-white/10 text-white hover:bg-white/20"
        style={{ top: 'max(0.75rem, var(--sat))' }}
      >
        <X size={20} />
      </button>
      <img src={src} alt="" onClick={(e) => e.stopPropagation()} className="max-h-full max-w-full rounded-lg object-contain shadow-2xl" />
    </div>
  )
}
