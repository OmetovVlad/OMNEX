export function skillQueryAt(text: string, caret: number, sigil: '$' | '/' = '$') {
  const pattern = sigil === '/' ? /(?:^|\s)\/([\p{L}\p{N}_-]*)$/u : /(?:^|[^\p{L}\p{N}_$\\])\$([\p{L}\p{N}_-]*)$/u
  const prefix = pattern.exec(text.slice(0, caret))
  if (!prefix) return null
  const suffix = /^[\p{L}\p{N}_-]*/u.exec(text.slice(caret))?.[0] || ''
  const end = caret + suffix.length
  if (sigil === '/' && !/^(?:$|[\s,!?;:]|\.(?![\p{L}\p{N}_./]))/u.test(text.slice(end))) return null
  return { start: caret - prefix[1].length - 1, end, query: prefix[1].toLowerCase() }
}

export function skillParts(text: string, names: readonly string[], sigil: '$' | '/' = '$') {
  const parts: { text: string; skill?: true }[] = []
  let end = 0
  if (names.length) {
    const known = new Set(names)
    const pattern = sigil === '/' ? /(^|\s)\/([\p{L}\p{N}_-]+)(?=$|[\s,!?;:]|\.(?![\p{L}\p{N}_./]))/gu : /(^|[^\p{L}\p{N}_$\\])\$([\p{L}\p{N}_-]+)/gu
    for (const match of text.matchAll(pattern)) {
      if (!known.has(match[2])) continue
      const start = match.index + match[1].length
      parts.push({ text: text.slice(end, start) }, { text: `${sigil}${match[2]}`, skill: true })
      end = start + match[2].length + 1
    }
  }
  parts.push({ text: text.slice(end) })
  return parts
}
