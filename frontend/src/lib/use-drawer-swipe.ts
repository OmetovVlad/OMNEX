import { useEffect, useState, type RefObject } from 'react'

/** Вкладки, галереи, прокрутка кода и выделение текста обрабатывают жест самостоятельно. */
function ownsGesture(target: Element) {
  if (target.closest('input, textarea, select, [contenteditable=true], .swiper, .xterm')) return true
  for (let el: Element | null = target; el && el !== document.body; el = el.parentElement) {
    if (el.scrollWidth > el.clientWidth + 1 && /^(auto|scroll)$/.test(getComputedStyle(el).overflowX)) return true
  }
  return Boolean(window.getSelection()?.toString())
}

export function useDrawerSwipe(panel: RefObject<HTMLElement | null>, mobile: boolean, open: boolean, setOpen: (open: boolean) => void, side: 'left' | 'right' = 'left') {
  const [offset, setOffset] = useState<number | null>(null)
  useEffect(() => {
    if (!mobile) return
    let startX = 0, startY = 0, width = 0, started = 0
    const direction = side === 'left' ? 1 : -1
    let tracking = false
    let dragging = false

    function reset() {
      tracking = false
      window.removeEventListener('touchend', end)
      window.removeEventListener('touchcancel', reset)
      dragging = false
      setOffset(null)
    }
    function move(e: TouchEvent) {
      if (!tracking) return
      // После чужой прокрутки браузер помечает touchmove как неотменяемое — жест всё равно ведём.
      if (e.touches.length !== 1) return reset()
      const dx = (e.touches[0].clientX - startX) * direction
      const dy = e.touches[0].clientY - startY
      if (!dragging) {
        if (Math.max(Math.abs(dx), Math.abs(dy)) < 8) return
        if (Math.abs(dx) < Math.abs(dy) * 1.3 || (open ? dx >= 0 : dx <= 0)) return reset()
        dragging = true
      }
      if (e.cancelable) e.preventDefault()
      setOffset(direction * Math.max(-width, Math.min(0, (open ? 0 : -width) + dx)))
    }
    function end(e: TouchEvent) {
      if (dragging) {
        const distance = (e.changedTouches[0].clientX - startX) * direction * (open ? -1 : 1)
        if (distance > width / 3 || (distance > 32 && distance / Math.max(1, performance.now() - started) > 0.5)) setOpen(!open)
      }
      reset()
    }
    function start(e: TouchEvent) {
      reset()
      const target = e.target
      if (e.touches.length !== 1 || !(target instanceof Element) || !panel.current) return
      if (document.querySelector('.sheet-backdrop, [aria-modal=true]') || ownsGesture(target)) return
      startX = e.touches[0].clientX
      const edgeDistance = side === 'left' ? startX : window.innerWidth - startX
      const startZone = side === 'left' ? window.innerWidth * 0.6 : Math.min(96, window.innerWidth / 4)
      if (open ? !(panel.current.contains(target) || target.closest('.drawer-backdrop')) : edgeDistance > startZone) return
      tracking = true
      startY = e.touches[0].clientY
      width = panel.current.getBoundingClientRect().width
      started = performance.now()
      window.addEventListener('touchend', end)
      window.addEventListener('touchcancel', reset)
    }
    // WebKit должен знать об отменяемом движении до начала касания.
    window.addEventListener('touchmove', move, { passive: false })
    window.addEventListener('touchstart', start, { passive: true })
    return () => {
      window.removeEventListener('touchstart', start)
      window.removeEventListener('touchmove', move)
      reset()
    }
  }, [panel, mobile, open, setOpen, side])
  return mobile ? offset : null
}
