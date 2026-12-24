import { useStore } from '../store'

/** Интерфейс открыт на самом рабочем ПК — его localhost доступен и этому браузеру. */
export const onThisPc = ['localhost', '127.0.0.1', '[::1]'].includes(location.hostname)

/** Имя рабочего ПК (где работают агенты) — с бэкенда; пока не пришло — общее «Рабочий ПК». */
export const usePcName = () => useStore((s) => s.meta?.host) || 'Рабочий ПК'
