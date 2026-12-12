/**
 * Голосовой ввод через Web Speech API браузера (Chrome, Edge, Safari, Android/iOS).
 * Сервер не участвует: распознаёт сам браузер (в Chrome — через сервис Google).
 * В Firefox и на страницах без HTTPS API нет — тогда кнопка микрофона не показывается.
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import { toast } from '../store'

const Ctor: any = typeof window !== 'undefined' && window.isSecureContext
  ? (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition || null
  : null

export const speechSupported = !!Ctor

const ERRORS: Record<string, string> = {
  'not-allowed': 'Нет доступа к микрофону — разрешите его в настройках сайта',
  'service-not-allowed': 'Браузер запретил распознавание речи',
  'audio-capture': 'Микрофон не найден',
  network: 'Распознавание речи недоступно: нет связи с сервисом браузера',
  'language-not-supported': 'Браузер не распознаёт этот язык',
}

/** Склеивает черновик и надиктованное через пробел. */
function join(base: string, said: string) {
  if (!said) return base
  if (!base) return said
  return /\s$/.test(base) ? base + said : `${base} ${said}`
}

/**
 * Диктовка в поле ввода: текст на момент старта остаётся, распознанное дописывается
 * после него и обновляется по ходу речи (промежуточные варианты тоже видны).
 */
export function useDictation(getText: () => string, setText: (t: string) => void) {
  const [listening, setListening] = useState(false)
  const rec = useRef<any>(null)
  const io = useRef({ getText, setText })
  useEffect(() => { io.current = { getText, setText } })

  /** Прервать без дописывания ещё не пришедших результатов (пользователь печатает или отправил). */
  const cancel = useCallback(() => {
    const r = rec.current
    if (!r) return
    rec.current = null
    setListening(false)
    try { r.abort() } catch { /* уже остановлено */ }
  }, [])

  /** Остановить, дождавшись последней фразы. */
  const stop = useCallback(() => {
    try { rec.current?.stop() } catch { cancel() }
  }, [cancel])

  const start = useCallback(() => {
    if (!Ctor || rec.current) return
    const r = new Ctor()
    r.lang = navigator.language || 'ru-RU'
    r.continuous = true
    r.interimResults = true
    const base = io.current.getText()
    r.onresult = (e: any) => {
      if (rec.current !== r) return
      let said = ''
      for (let i = 0; i < e.results.length; i++) said += e.results[i][0].transcript
      io.current.setText(join(base, said.trim().replace(/\s+/g, ' ')))
    }
    r.onerror = (e: any) => {
      if (e.error === 'no-speech' || e.error === 'aborted') return
      toast(ERRORS[e.error] || `Ошибка распознавания речи: ${e.error}`)
    }
    r.onend = () => {
      if (rec.current !== r) return
      rec.current = null
      setListening(false)
    }
    rec.current = r
    try {
      r.start()
      setListening(true)
    } catch (e: any) {
      rec.current = null
      toast(e?.message || 'Не удалось включить микрофон')
    }
  }, [])

  useEffect(() => cancel, [cancel])

  return { listening, start, stop, cancel, toggle: () => (rec.current ? stop() : start()) }
}
