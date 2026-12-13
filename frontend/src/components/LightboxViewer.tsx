import 'swiper/css'
import 'swiper/css/thumbs'
import 'swiper/css/zoom'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import type { Swiper as SwiperClass } from 'swiper'
import { A11y, FreeMode, Keyboard, Thumbs, Zoom } from 'swiper/modules'
import { Swiper, SwiperSlide } from 'swiper/react'
import { downloadFile } from '../lib/files'
import { ChevronLeft, ChevronRight, Download, ImageOff, Loader2, Minus, Plus, X } from '../lib/icons'
import { useLocalFiles } from '../lib/local-file'
import { closeLightbox, toast, type LightboxImage } from '../store'

const MAX_ZOOM = 5
const STEP = 1.6

/** Масштаб кнопками, колесом и клавишами; щипок и двойной тап Swiper обрабатывает сам. */
function zoomTo(swiper: SwiperClass, scale: number) {
  if (scale <= 1.01) swiper.zoom.out()
  else swiper.zoom.in(Math.min(scale, MAX_ZOOM))
}

function RoundButton({ title, onClick, disabled, children, className = '' }: { title: string; onClick: () => void; disabled?: boolean; children: ReactNode; className?: string }) {
  return (
    <button
      type="button"
      title={title}
      aria-label={title}
      disabled={disabled}
      onClick={onClick}
      className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-white/10 text-white hover:bg-white/20 disabled:opacity-35 disabled:hover:bg-white/10 ${className}`}
    >
      {children}
    </button>
  )
}

/** Просмотр картинок поверх страницы: листание, миниатюры, увеличение до ×5 (щипок, двойной тап/клик, колесо, +/−). */
export default function LightboxViewer({ images, index }: { images: LightboxImage[]; index: number }) {
  const [main, setMain] = useState<SwiperClass | null>(null)
  const [thumbs, setThumbs] = useState<SwiperClass | null>(null)
  const [active, setActive] = useState(index)
  const [scale, setScale] = useState(1)
  const area = useRef<HTMLDivElement>(null)
  const urls = useLocalFiles(images.filter((i) => i.local).map((i) => i.src))
  const many = images.length > 1
  const current = images[active]
  const srcOf = (image: LightboxImage) => (image.local ? urls[image.src] : image.src)

  useEffect(() => {
    const el = area.current
    if (!el || !main) return
    // Колесо и жест трекпада — плавное увеличение; страница под просмотрщиком не прокручивается.
    const onWheel = (e: WheelEvent) => {
      e.preventDefault()
      zoomTo(main, (main.zoom.scale || 1) * Math.exp(-e.deltaY * 0.002))
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === '+' || e.key === '=') zoomTo(main, (main.zoom.scale || 1) * STEP)
      else if (e.key === '-') zoomTo(main, (main.zoom.scale || 1) / STEP)
      else if (e.key === '0') main.zoom.out()
    }
    el.addEventListener('wheel', onWheel, { passive: false })
    window.addEventListener('keydown', onKey)
    return () => {
      el.removeEventListener('wheel', onWheel)
      window.removeEventListener('keydown', onKey)
    }
  }, [main])

  return (
    <>
      <div className="flex shrink-0 items-center gap-1.5 px-2 pb-2" style={{ paddingTop: 'max(0.5rem, var(--sat))' }}>
        <div className="min-w-0 flex-1 truncate px-2 text-sm text-white/80" aria-live="polite">
          {many && <span className="tabular-nums">{active + 1} / {images.length}</span>}
          {many && current?.name && ' · '}
          {current?.name}
        </div>
        <RoundButton title="Уменьшить" disabled={!main || scale <= 1} onClick={() => main && zoomTo(main, scale / STEP)}><Minus size={18} /></RoundButton>
        <button
          type="button"
          title="Исходный размер"
          onClick={() => main?.zoom.out()}
          className="hidden w-12 text-center text-xs tabular-nums text-white/70 hover:text-white sm:block"
        >
          {Math.round(scale * 100)}%
        </button>
        <RoundButton title="Увеличить" disabled={!main || scale >= MAX_ZOOM} onClick={() => main && zoomTo(main, scale * STEP)}><Plus size={18} /></RoundButton>
        {current?.path && (
          <RoundButton title="Скачать" onClick={() => downloadFile(current.path!).catch((e) => toast(e.message))}><Download size={18} /></RoundButton>
        )}
        <RoundButton title="Закрыть" onClick={closeLightbox}><X size={20} /></RoundButton>
      </div>

      <div ref={area} className="relative min-h-0 flex-1">
        <Swiper
          className="lightbox-main h-full w-full"
          modules={[Zoom, Keyboard, Thumbs, A11y]}
          initialSlide={index}
          spaceBetween={24}
          zoom={{ maxRatio: MAX_ZOOM, toggle: true }}
          keyboard={{ enabled: true }}
          thumbs={{ swiper: thumbs && !thumbs.destroyed ? thumbs : null }}
          a11y={{ prevSlideMessage: 'Предыдущая картинка', nextSlideMessage: 'Следующая картинка', slideLabelMessage: '{{index}} из {{slidesLength}}' }}
          onSwiper={setMain}
          onSlideChange={(s) => { setActive(s.activeIndex); setScale(1) }}
          onZoomChange={(_, value) => setScale(value)}
          // тап по фону вокруг картинки закрывает просмотр (если она не увеличена)
          onClick={(s, e) => { if ((s.zoom.scale || 1) <= 1 && !(e.target as Element | null)?.closest?.('img')) closeLightbox() }}
        >
          {images.map((image, i) => {
            const src = srcOf(image)
            return (
              <SwiperSlide key={i} zoom>
                {src ? <img src={src} alt={image.name || ''} draggable={false} className="select-none" />
                  : src === false ? <span className="flex items-center gap-2 text-sm text-white/70"><ImageOff size={16} /> Не удалось загрузить{image.name ? `: ${image.name}` : ''}</span>
                  : <Loader2 size={28} className="animate-spin text-white/60" />}
              </SwiperSlide>
            )
          })}
        </Swiper>
        {many && <>
          <RoundButton title="Предыдущая" disabled={active === 0} onClick={() => main?.slidePrev()} className="absolute top-1/2 left-3 z-10 hidden -translate-y-1/2 sm:flex"><ChevronLeft size={22} /></RoundButton>
          <RoundButton title="Следующая" disabled={active === images.length - 1} onClick={() => main?.slideNext()} className="absolute top-1/2 right-3 z-10 hidden -translate-y-1/2 sm:flex"><ChevronRight size={22} /></RoundButton>
        </>}
      </div>

      {many && (
        <div className="shrink-0 px-3 pt-2" style={{ paddingBottom: 'max(0.5rem, var(--sab))' }}>
          <Swiper
            className="lightbox-thumbs"
            modules={[FreeMode, Thumbs]}
            onSwiper={setThumbs}
            slidesPerView="auto"
            spaceBetween={8}
            freeMode
            watchSlidesProgress
          >
            {images.map((image, i) => {
              const src = srcOf(image)
              return (
                <SwiperSlide key={i} className="!h-14 !w-14 cursor-pointer overflow-hidden rounded-md opacity-45 ring-white transition-opacity sm:!h-16 sm:!w-16 [&.swiper-slide-thumb-active]:opacity-100 [&.swiper-slide-thumb-active]:ring-2 [&.swiper-slide-thumb-active]:ring-inset">
                  {src ? <img src={src} alt="" draggable={false} className="h-full w-full object-cover" />
                    : <span className="flex h-full w-full items-center justify-center bg-white/10 text-white/50">{src === false ? <ImageOff size={14} /> : null}</span>}
                </SwiperSlide>
              )
            })}
          </Swiper>
        </div>
      )}
    </>
  )
}
