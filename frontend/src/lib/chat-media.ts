/** Ленивая загрузка картинок пользователя из локального кеша. На сервере встроенный base64
 *  в снимках заменён строками 'omnex-media:<sha256hex>' — это ключ, а не адрес. Картинка
 *  подтягивается по мере монтирования видимых сообщений: сначала IndexedDB (readMedia),
 *  при промахе — запрос через WebSocket ({op:'chat_media'} через requestChatMedia из store),
 *  полученный src отдаётся всем подписчикам ключа и сохраняется в кеш (writeMedia); если
 *  значение пришло из самого кеша, повторной записи нет (не трогает лимит и вытеснение).
 *
 *  Запросы дедуплицируются по паре (sid, ключ): повторные подписчики подключаются к идущему
 *  запросу. WS-пакет отправляется только когда подтверждён snapshot этого чата (notifyChatSnapshot
 *  метит sid) И чтение IDB завершено и прошло мимо; второй запрос не отправляется, пока первый
 *  в полёте или чтение ещё идёт. Пустой ответ сервера освобождает место для повтора при
 *  следующем snapshot. Ответ без активного запроса игнорируется. При unmount (release) запись
 *  убирается, поздние ответы отсеиваются; disconnect/выход (resetChatMedia) сбрасывает всё
 *  вместе с метками подписок — между чатами и эпохами утечек нет. Глобального кеша src в
 *  памяти нет: данные живут только в IndexedDB и в смонтированных компонентах. */
import { readMedia, writeMedia } from './chat-cache'

/** Префикс ключа медиа в снимках: им помечены только заменяемые ссылки, в DOM их нет. */
export const OMNEX_MEDIA = 'omnex-media:'

type Listener = (src: string | null) => void

type Entry = {
  sid: string
  key: string
  /** Отправка одного пакета на ключ; вернёт false, если сокет недоступен. */
  resend?: () => boolean
  listeners: Set<Listener>
  /** Чтение из IndexedDB ещё не закончилось. */
  reading: boolean
  /** Пакет chat_media уже отправлен и ждёт ответа: повторять нельзя. */
  sent: boolean
}

/** Sid чатов с подтверждённой подпиской: до первого snapshot этого sid картинки не запрашиваем. */
const subscribed = new Set<string>()
/** Ожидающие пары (sid, ключ): пока запись есть, ответ будет принят; без неё — игнорируется. */
const pending = new Map<string, Entry>()

const idOf = (sid: string, key: string) => JSON.stringify([sid, key])

/** Успех: раздаём подписчикам; запись в кеш только для значений, пришедших с сервера. */
function settleOk(entry: Entry, src: string, cached: boolean) {
  pending.delete(idOf(entry.sid, entry.key))
  if (!cached) void writeMedia(entry.sid, entry.key, src)
  for (const done of entry.listeners) done(src)
}

/** Отправить пакет, если все гейты открыты: sid подтверждён, чтения нет, пакета нет. */
function trySend(entry: Entry) {
  if (!subscribed.has(entry.sid) || entry.reading || entry.sent) return
  entry.sent = entry.resend?.() === true // сокет закрыт: sentinel снят, повторим по snapshot
}

/** Инициализация записи: читаем кеш; при попадании разрешаем без WS и без записи обратно,
 *  при промахе ждём подтверждённую подписку и отправляем запрос. Пропавшая запись отменяет всё. */
async function initialize(entry: Entry) {
  const cached = await readMedia(entry.sid, entry.key)
  if (pending.get(idOf(entry.sid, entry.key)) !== entry) return // размонтирован или сброшен
  entry.reading = false
  if (typeof cached === 'string' && cached) { settleOk(entry, cached, true); return }
  trySend(entry)
}

/** Подписаться на разрешение ключа. Возвращает обещание и снятие подписки: release вызывается
 *  при unmount и убирает ожидающую запись, чтобы поздние ответы были проигнорированы. */
export function loadMedia(sid: string, key: string, resend?: () => boolean): { promise: Promise<string | null>; release: () => void } {
  const id = idOf(sid, key)
  let entry = pending.get(id)
  if (!entry) {
    entry = { sid, key, resend, listeners: new Set(), reading: true, sent: false }
    pending.set(id, entry)
    void initialize(entry)
  }
  const current = entry
  let onResolve: Listener = () => {}
  const promise = new Promise<string | null>((resolve) => { onResolve = resolve })
  current.listeners.add(onResolve)
  return {
    promise,
    release: () => {
      current.listeners.delete(onResolve)
      if (!current.listeners.size && pending.get(id) === current) pending.delete(id)
    },
  }
}

/** Доставка ответа сервера ({type:'chat_media'}). Без активного запроса для этой пары
 *  (sid, ключ) сообщение игнорируется: оно может относиться к другому чату или эпохе.
 *  Пустой src не убивает ожидание: помечаем ключ готовым к повтору по следующему snapshot. */
export function receiveChatMedia(m: { sid: string; key: string; src: string | null }) {
  if (!m || typeof m.sid !== 'string' || typeof m.key !== 'string') return
  const entry = pending.get(idOf(m.sid, m.key))
  if (!entry) return // нет текущего запроса — игнорируем
  if (typeof m.src === 'string' && m.src) settleOk(entry, m.src, false)
  else entry.sent = false // неудача: новый запрос разрешим при следующем snapshot того же чата
}

/** Snapshot чата: sid считается подписанным; незавершённые ожидания повторяются, но только
 *  если предыдущий пакет не в полёте и чтение IDB уже закончено. Мёртвые записи удаляются. */
export function notifyChatSnapshot(sid: string) {
  if (typeof sid !== 'string' || !sid) return
  subscribed.add(sid)
  for (const [id, entry] of pending) {
    if (entry.sid !== sid) continue
    if (!entry.listeners.size) { pending.delete(id); continue }
    trySend(entry)
  }
}

/** Disconnect, выход, смена scope: метки подписок снимаются, все незавершённые ожидания
 *  получают null, записи стираются — переподключение начнёт заново с нового snapshot. */
export function resetChatMedia() {
  for (const [, entry] of pending) for (const done of entry.listeners) done(null)
  pending.clear()
  subscribed.clear()
}