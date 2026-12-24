// Тонкая обёртка над Telegram Mini App. Вне Telegram всё молча ничего не делает.

type WebApp = {
  initData: string
  version: string
  ready(): void
  expand(): void
  disableVerticalSwipes?(): void
  setHeaderColor?(c: string): void
  setBackgroundColor?(c: string): void
  setBottomBarColor?(c: string): void
  isVersionAtLeast(v: string): boolean
  BackButton: { show(): void; hide(): void; onClick(cb: () => void): void; offClick(cb: () => void): void }
  HapticFeedback?: {
    notificationOccurred(t: 'success' | 'warning' | 'error'): void
    impactOccurred(t: 'light' | 'medium' | 'heavy'): void
  }
}

const wa: WebApp | undefined = (window as any).Telegram?.WebApp
export const tg: WebApp | null = wa && wa.initData ? wa : null
export const inTelegram = !!tg

export function initTelegram() {
  if (!tg) return
  tg.ready()
  tg.expand()
  // иначе свайп вниз по чату сворачивает мини-приложение
  if (tg.isVersionAtLeast('7.7')) tg.disableVerticalSwipes?.()
  // цвета шапки и фона Telegram выставляет applyTheme() — под текущую тему
  document.documentElement.classList.add('tg')
  allowSelection()
}

/**
 * Telegram для iOS добавляет в каждое мини-приложение стиль, который запрещает выделять текст
 * и открывать меню ссылки долгим нажатием. Для чата с кодом и ответами это ломает копирование — убираем его.
 * Стиль появляется при загрузке страницы, до или после нашего кода, поэтому следим за <head>.
 */
export function allowSelection() {
  const clean = () => {
    for (const style of document.head.querySelectorAll('style')) {
      const css = style.textContent || ''
      if (css.length < 1000 && css.includes('-webkit-touch-callout:none') && css.includes('-webkit-user-select:none')) style.remove()
    }
  }
  clean()
  new MutationObserver(clean).observe(document.head, { childList: true })
}

export function haptic(kind: 'success' | 'warning' | 'error') {
  if (tg?.isVersionAtLeast('6.1')) tg.HapticFeedback?.notificationOccurred(kind)
}

let backHandler: (() => void) | null = null
export function setBackButton(handler: (() => void) | null) {
  if (!tg?.isVersionAtLeast('6.1')) return
  if (backHandler) tg.BackButton.offClick(backHandler)
  backHandler = handler
  if (handler) {
    tg.BackButton.onClick(handler)
    tg.BackButton.show()
  } else tg.BackButton.hide()
}
