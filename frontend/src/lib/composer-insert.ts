/**
 * Окна «Возможности» и «Исполнители» живут вне чата и следуют за текущим чатом.
 * Вставку текста они передают событием; поле ввода нужного чата его принимает.
 */
const EVENT = 'composer-insert'
type Detail = { sid: string; text: string }

export function insertIntoComposer(sid: string, text: string) {
  window.dispatchEvent(new CustomEvent<Detail>(EVENT, { detail: { sid, text } }))
}

/** Подписка поля ввода чата sid; возвращает отписку (удобно прямо из useEffect). */
export function onComposerInsert(sid: string, insert: (text: string) => void) {
  const listener = (e: Event) => {
    const { detail } = e as CustomEvent<Detail>
    if (detail.sid === sid) insert(detail.text)
  }
  window.addEventListener(EVENT, listener)
  return () => window.removeEventListener(EVENT, listener)
}
