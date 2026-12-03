/**
 * Окна «Возможности» и «Исполнители» живут вне чата и следуют за текущим чатом.
 * Вставку текста они передают событием; поле ввода нужного чата его принимает.
 * append — дописать к черновику (панели аддонов), иначе текст заменяет черновик.
 */
const EVENT = 'composer-insert'
type Detail = { sid: string; text: string; append?: boolean }

export function insertIntoComposer(sid: string, text: string, append = false) {
  window.dispatchEvent(new CustomEvent<Detail>(EVENT, { detail: { sid, text, append } }))
}

/** Подписка поля ввода чата sid; возвращает отписку (удобно прямо из useEffect). */
export function onComposerInsert(sid: string, insert: (text: string, append: boolean) => void) {
  const listener = (e: Event) => {
    const { detail } = e as CustomEvent<Detail>
    if (detail.sid === sid) insert(detail.text, !!detail.append)
  }
  window.addEventListener(EVENT, listener)
  return () => window.removeEventListener(EVENT, listener)
}

/** Черновик только что созданного чата: поле ввода могло уже открыться, а могло ещё нет — покрываем оба случая. */
export function setComposerDraft(sid: string, text: string) {
  try { sessionStorage.setItem(`draft:${sid}`, text) } catch { /* без хранилища черновик просто не сохранится */ }
  insertIntoComposer(sid, text)
}
