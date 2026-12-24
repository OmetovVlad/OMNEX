import { useEffect, useRef, useState, type RefObject } from 'react'

/** Текст, выделенный внутри root; пустая строка — выделения там нет. */
export function selectedText(root: Node | null | undefined): string {
  const selection = document.getSelection()
  if (!root || !selection || selection.isCollapsed || !root.contains(selection.anchorNode)) return ''
  return selection.toString()
}

// Выделили и забыли: дольше этого ответ не задерживаем.
const HOLD_MS = 20_000

/**
 * Текст ответа, который ещё пишется. Пока в нём что-то выделено, отдаём прежний:
 * перерисовка заменила бы текст под выделением и сбросила его.
 */
export function useTextWhileSelected(box: RefObject<HTMLElement | null>, text: string, live: boolean): string {
  const [held, setHeld] = useState<string | null>(null)
  const latest = useRef(text)
  useEffect(() => { latest.current = text }, [text])
  const watching = live || held !== null
  useEffect(() => {
    if (!watching) return
    let timer: number | undefined
    const onChange = () => {
      clearTimeout(timer)
      const inside = !!selectedText(box.current)
      setHeld((prev) => (inside ? prev ?? latest.current : null))
      if (inside) timer = window.setTimeout(() => setHeld(null), HOLD_MS)
    }
    document.addEventListener('selectionchange', onChange)
    return () => {
      clearTimeout(timer)
      document.removeEventListener('selectionchange', onChange)
    }
  }, [box, watching])
  return held ?? text
}
