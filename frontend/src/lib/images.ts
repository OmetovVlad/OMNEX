export type Attachment = { id: string; media_type: string; data: string; url: string }

const MAX_SIDE = 1568 // больше Claude всё равно уменьшает
const KEEP_BYTES = 1_000_000

function readDataUrl(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const r = new FileReader()
    r.onload = () => resolve(r.result as string)
    r.onerror = () => reject(r.error)
    r.readAsDataURL(blob)
  })
}

function loadImage(url: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new Image()
    img.onload = () => resolve(img)
    img.onerror = () => reject(new Error('Не удалось прочитать картинку'))
    img.src = url
  })
}

/** Уменьшает картинку до 1568 px по длинной стороне; маленькие PNG/JPEG/WebP оставляет как есть. */
export async function prepareImage(file: File): Promise<Attachment> {
  if (!file.type.startsWith('image/')) throw new Error(`${file.name}: это не картинка`)
  const original = await readDataUrl(file)
  const img = await loadImage(original)
  const scale = Math.min(1, MAX_SIDE / Math.max(img.naturalWidth, img.naturalHeight))
  const keep = scale === 1 && file.size <= KEEP_BYTES && ['image/png', 'image/jpeg', 'image/webp'].includes(file.type)

  let url = original
  if (!keep) {
    const canvas = document.createElement('canvas')
    canvas.width = Math.round(img.naturalWidth * scale)
    canvas.height = Math.round(img.naturalHeight * scale)
    const ctx = canvas.getContext('2d')!
    ctx.fillStyle = '#fff' // прозрачность в JPEG — белый фон
    ctx.fillRect(0, 0, canvas.width, canvas.height)
    ctx.drawImage(img, 0, 0, canvas.width, canvas.height)
    url = canvas.toDataURL('image/jpeg', 0.88)
  }
  const [head, data] = url.split(',', 2)
  const media_type = head.match(/data:(.*?);/)?.[1] || 'image/jpeg'
  return { id: crypto.randomUUID(), media_type, data, url }
}
