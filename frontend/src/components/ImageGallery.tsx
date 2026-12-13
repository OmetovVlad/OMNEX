import 'swiper/css'
import 'swiper/css/thumbs'
import { useState, type ReactNode } from 'react'
import type { Swiper as SwiperClass } from 'swiper'
import { A11y, FreeMode, Thumbs } from 'swiper/modules'
import { Swiper, SwiperSlide } from 'swiper/react'
import { ChevronLeft, ChevronRight, ImageOff, Loader2 } from '../lib/icons'
import { useLocalFiles } from '../lib/local-file'
import type { SentFile } from '../lib/sent-files'
import { openGallery } from '../store'

const arrow = 'absolute top-1/2 z-10 hidden h-9 w-9 -translate-y-1/2 items-center justify-center rounded-full border border-line bg-surface/85 text-fg shadow-sm backdrop-blur hover:bg-surface disabled:opacity-0 sm:flex'

/** Несколько картинок в чате: слайдер с миниатюрами; нажатие открывает просмотр с увеличением. */
export default function ImageGallery({ files, footer }: { files: SentFile[]; footer: (file: SentFile) => ReactNode }) {
  const urls = useLocalFiles(files.map((f) => f.path))
  const [main, setMain] = useState<SwiperClass | null>(null)
  const [thumbs, setThumbs] = useState<SwiperClass | null>(null)
  const [active, setActive] = useState(0)
  const open = (i: number) => openGallery(files.map((f) => ({ src: f.path, local: true, name: f.name, path: f.path })), i)

  return (
    <div className="w-full max-w-xl space-y-1.5" data-gallery>
      <div className="relative overflow-hidden rounded-lg border border-line bg-surface2">
        <Swiper
          className="gallery-main h-[min(56vh,420px)]"
          modules={[Thumbs, A11y]}
          spaceBetween={8}
          thumbs={{ swiper: thumbs && !thumbs.destroyed ? thumbs : null }}
          a11y={{ prevSlideMessage: 'Предыдущая картинка', nextSlideMessage: 'Следующая картинка', slideLabelMessage: '{{index}} из {{slidesLength}}' }}
          onSwiper={setMain}
          onSlideChange={(s) => setActive(s.activeIndex)}
        >
          {files.map((f, i) => {
            const url = urls[f.path]
            return (
              <SwiperSlide key={f.path} className="!flex items-center justify-center">
                {url ? (
                  <button type="button" title="Открыть" onClick={() => open(i)} className="flex h-full w-full cursor-zoom-in items-center justify-center">
                    <img src={url} alt={f.name} draggable={false} className="max-h-full max-w-full select-none object-contain" />
                  </button>
                ) : url === false ? (
                  <span className="flex items-center gap-1.5 text-xs text-faint"><ImageOff size={14} /> Не удалось загрузить: {f.name}</span>
                ) : (
                  <Loader2 size={22} className="animate-spin text-faint" />
                )}
              </SwiperSlide>
            )
          })}
        </Swiper>
        <span className="pointer-events-none absolute top-2 right-2 z-10 rounded-full bg-black/55 px-2 py-0.5 text-xs tabular-nums text-white" aria-hidden="true">
          {active + 1} / {files.length}
        </span>
        <button type="button" aria-label="Предыдущая картинка" disabled={active === 0} onClick={() => main?.slidePrev()} className={`${arrow} left-2`}><ChevronLeft size={18} /></button>
        <button type="button" aria-label="Следующая картинка" disabled={active === files.length - 1} onClick={() => main?.slideNext()} className={`${arrow} right-2`}><ChevronRight size={18} /></button>
      </div>

      <Swiper modules={[FreeMode, Thumbs]} onSwiper={setThumbs} slidesPerView="auto" spaceBetween={6} freeMode watchSlidesProgress className="gallery-thumbs">
        {files.map((f) => {
          const url = urls[f.path]
          return (
            <SwiperSlide key={f.path} title={f.name} className="!h-14 !w-14 cursor-pointer overflow-hidden rounded-md border-2 border-transparent opacity-55 transition-opacity hover:opacity-80 [&.swiper-slide-thumb-active]:border-accent [&.swiper-slide-thumb-active]:opacity-100">
              {url ? <img src={url} alt={f.name} draggable={false} className="h-full w-full object-cover" />
                : <span className="flex h-full w-full items-center justify-center bg-surface2 text-faint">{url === false ? <ImageOff size={14} /> : null}</span>}
            </SwiperSlide>
          )
        })}
      </Swiper>

      {footer(files[active])}
    </div>
  )
}
