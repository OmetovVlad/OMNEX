/** Resolve local document assets without turning relative paths into WebApp HTTP URLs. */
export function markdownUrl(value: string, documentPath?: string): { url: string; local: boolean } {
  // «/D:/Projects/…» — путь Windows, записанный как часть адреса
  if (/^\/[a-z]:[\\/]/i.test(value)) value = value.slice(1)
  if (/^(?:[a-z]:[\\/]|\\\\[^\\]+\\|~[\\/]|\/[a-z]\/)/i.test(value)) {
    try { return { url: decodeURIComponent(value), local: true } }
    catch { return { url: value, local: true } }
  }
  if (!documentPath || /^(?:[a-z][a-z0-9+.-]*:|\/\/|#)/i.test(value)) return { url: value, local: false }
  try {
    const path = documentPath.replace(/\\/g, '/')
    const base = path.startsWith('//') ? `file:${path}` : `file://${path.startsWith('/') ? '' : '/'}${path}`
    const resolved = new URL(value.replace(/\\/g, '/'), base)
    let result = decodeURIComponent(resolved.pathname)
    if (resolved.host) result = `//${resolved.host}${result}`
    else if (/^\/[a-z]:\//i.test(result)) result = result.slice(1)
    if (documentPath.includes('\\')) result = result.replace(/\//g, '\\')
    return { url: result, local: true }
  } catch { return { url: '', local: false } }
}
