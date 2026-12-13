import { Loader2 } from '../lib/icons'
import { lazy, Suspense, useEffect } from 'react'
import { closeLightbox, useStore } from '../store'
import { useScrollLock } from './Sheet'

// Swiper грузится отдельным чанком при первом открытии картинки.
const Viewer = lazy(() => import('./LightboxViewer'))

/** Просмотр картинок поверх страницы: закрывается крестиком, тапом по фону, Esc или «Назад» в Telegram. */
export function Lightbox() {
  const state = useStore((s) => s.lightbox)
  useScrollLock(!!state) // фон не прокручивается и не пружинит (iOS), пока открыт просмотр
  useEffect(() => {
    if (!state) return
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && closeLightbox()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [state])
  if (!state) return null
  return (
    <div role="dialog" aria-modal="true" aria-label="Просмотр картинки" className="lightbox fade-in fixed inset-0 z-[60] flex flex-col bg-black/95 backdrop-blur-sm">
      <Suspense fallback={<div className="flex flex-1 items-center justify-center text-white/60"><Loader2 size={28} className="animate-spin" /></div>}>
        <Viewer key={`${state.index}:${state.images.map((i) => i.src).join('|')}`} images={state.images} index={state.index} />
      </Suspense>
    </div>
  )
}
