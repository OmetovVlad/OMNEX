import { useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from 'react'

/** Пока открыта шторка/панель — фон (чат) не прокручивается. Счётчик: несколько слоёв поверх друг друга. */
let locks = 0
export function useScrollLock(active: boolean) {
  useEffect(() => {
    if (!active) return
    locks++
    document.documentElement.classList.add('scroll-locked')
    return () => {
      locks--
      if (locks <= 0) {
        locks = 0
        document.documentElement.classList.remove('scroll-locked')
      }
    }
  }, [active])
}

const MOBILE_QUERY = '(max-width: 767px)'
export const isMobile = () => window.matchMedia(MOBILE_QUERY).matches

const watchMobile = (onChange: () => void) => {
  const query = window.matchMedia(MOBILE_QUERY)
  query.addEventListener('change', onChange)
  return () => query.removeEventListener('change', onChange)
}
/** То же, что isMobile, но перерисовывает компонент при пересечении границы. */
export const useIsMobile = () => useSyncExternalStore(watchMobile, isMobile)

/**
 * Нижняя шторка как в iOS: тянется за язычок/шапку, закрывается свайпом вниз
 * (дальше 90 px или быстрым движением), иначе возвращается. Если содержимое
 * прокручено в самый верх — свайп вниз по нему тоже тянет шторку.
 */
export function Sheet({ onClose, children, className = '', layer = 'z-40' }: { onClose: () => void; children: ReactNode; className?: string; layer?: string }) {
  const [dy, setDy] = useState(0)
  const [closing, setClosing] = useState(false)
  const drag = useRef<{ y: number; t: number; active: boolean; fromHandle: boolean } | null>(null)
  const body = useRef<HTMLDivElement>(null)
  useScrollLock(true)

  const close = () => {
    setClosing(true)
    setTimeout(onClose, 180)
  }

  const start = (e: React.TouchEvent, fromHandle: boolean) => {
    drag.current = { y: e.touches[0].clientY, t: Date.now(), active: false, fromHandle }
  }
  const move = (e: React.TouchEvent) => {
    const d = drag.current
    if (!d) return
    const delta = e.touches[0].clientY - d.y
    const atTop = (body.current?.scrollTop ?? 0) <= 0
    if (!d.active && delta > 4 && (d.fromHandle || atTop)) d.active = true
    if (d.active) setDy(Math.max(0, delta))
  }
  const end = () => {
    const d = drag.current
    drag.current = null
    if (!d?.active) return
    const speed = dy / Math.max(1, Date.now() - d.t)
    if (dy > 90 || speed > 0.6) close()
    else setDy(0)
  }

  return (
    <div className={`fixed inset-0 ${layer}`}>
      <div
        className={`sheet-backdrop absolute inset-0 bg-black/40 transition-opacity duration-200 ${closing ? 'opacity-0' : 'opacity-100'}`}
        onClick={close}
      />
      <div
        className={`safe-x absolute inset-x-0 bottom-0 flex max-h-[min(85dvh,calc(100dvh-var(--sat)))] flex-col rounded-t-2xl border-t border-line bg-surface shadow-2xl ${dy === 0 && !closing ? 'transition-transform duration-200' : ''} ${className}`}
        style={{ transform: closing ? 'translateY(100%)' : `translateY(${dy}px)`, transition: closing ? 'transform 0.18s ease-in' : undefined }}
        onTouchMove={move}
        onTouchEnd={end}
        onTouchCancel={end}
      >
        {/* язычок и шапка — за них шторку можно тянуть всегда */}
        <div className="flex shrink-0 cursor-grab touch-none justify-center pt-2 pb-1.5" onTouchStart={(e) => start(e, true)}>
          <div className="h-1.5 w-10 rounded-full bg-line" />
        </div>
        <div ref={body} className="sheet-body safe-bottom min-h-0 flex-1 overflow-y-auto" onTouchStart={(e) => start(e, false)}>
          {children}
        </div>
      </div>
    </div>
  )
}
