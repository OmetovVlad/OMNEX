export function skillQueryAt(text: string, caret: number) {
  const prefix = /(?:^|[^\p{L}\p{N}_$\\])\$([\p{L}\p{N}_-]*)$/u.exec(text.slice(0, caret))
  if (!prefix) return null
  const suffix = /^[\p{L}\p{N}_-]*/u.exec(text.slice(caret))?.[0] || ''
  return { start: caret - prefix[1].length - 1, end: caret + suffix.length, query: prefix[1].toLowerCase() }
}

export function skillParts(text: string, names: readonly string[]) {
  const parts: { text: string; skill?: true }[] = []
  let end = 0
  if (names.length) {
    const known = new Set(names)
    for (const match of text.matchAll(/(^|[^\p{L}\p{N}_$\\])\$([\p{L}\p{N}_-]+)/gu)) {
      if (!known.has(match[2])) continue
      const start = match.index + match[1].length
      parts.push({ text: text.slice(end, start) }, { text: `$${match[2]}`, skill: true })
      end = start + match[2].length + 1
    }
  }
  parts.push({ text: text.slice(end) })
  return parts
}
