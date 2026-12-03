import { useStore } from '../store'

/** Имя рабочего ПК (где работают агенты) — с бэкенда; пока не пришло — общее «Рабочий ПК». */
export const usePcName = () => useStore((s) => s.meta?.host) || 'Рабочий ПК'
