import { useLayoutEffect, useState, type RefObject } from 'react'

export function useElementSize(ref: RefObject<HTMLElement | null>, { parent = false, active = true } = {}) {
  const [size, setSize] = useState({ width: window.innerWidth, height: window.innerHeight })
  useLayoutEffect(() => {
    const element = parent ? ref.current?.parentElement : ref.current
    if (!active || !element) return
    const measure = () => {
      const { width, height } = element.getBoundingClientRect()
      setSize((old) => old.width === width && old.height === height ? old : { width, height })
    }
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(element)
    return () => observer.disconnect()
  }, [ref, parent, active])
  return size
}
