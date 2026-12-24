/** Копирование текста. Без HTTPS (адрес ПК в локальной сети) и в части WebView нет navigator.clipboard — копируем через выделение. */
export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text)
    return true
  } catch { /* пробуем старый способ */ }
  const area = document.createElement('textarea')
  area.value = text
  area.readOnly = true // без этого на телефоне открывается клавиатура
  area.style.cssText = 'position:fixed;top:0;left:0;opacity:0'
  document.body.appendChild(area)
  const focused = document.activeElement
  area.select()
  try { return document.execCommand('copy') } catch { return false } finally {
    area.remove()
    if (focused instanceof HTMLElement) focused.focus({ preventScroll: true })
  }
}
