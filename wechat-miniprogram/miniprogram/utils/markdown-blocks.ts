/**
 * 工作台 Markdown 块级解析器（确定性、无 HTML、无第三方依赖）。
 *
 * 只支持渲染所需子集：标题、段落、列表（最多两层）、表格、代码块、引用、分隔线。
 * 输出结构给 WXML 原生块渲染；解析失败时保留原文段落，不丢内容。
 */

export interface MdInline {
  text: string
  bold?: boolean
  code?: boolean
  cite?: boolean
}

export interface MdListItem {
  segments: MdInline[]
  depth: number
}

export type MdBlock =
  | { type: 'heading'; level: number; segments: MdInline[] }
  | { type: 'paragraph'; segments: MdInline[] }
  | { type: 'list'; ordered: boolean; items: MdListItem[] }
  | { type: 'table'; header: MdInline[][]; rows: MdInline[][][] }
  | { type: 'code'; lang: string; text: string }
  | { type: 'quote'; segments: MdInline[] }
  | { type: 'hr' }

function parseInline(text: string): MdInline[] {
  const segments: MdInline[] = []
  const pattern = /(\*\*[^*]+\*\*|`[^`]+`|\[\[[0-9]+\]\]|\[[^\]]+\]\([^)]*\))/g
  let last = 0
  for (const match of text.matchAll(pattern)) {
    const start = match.index ?? 0
    if (start > last) segments.push({ text: text.slice(last, start) })
    const raw = match[0]
    if (raw.startsWith('**')) segments.push({ text: raw.slice(2, -2), bold: true })
    else if (raw.startsWith('`')) segments.push({ text: raw.slice(1, -1), code: true })
    else if (raw.startsWith('[[')) segments.push({ text: raw, cite: true })
    else {
      const label = raw.replace(/^\[([^\]]+)\]\([^)]*\)$/, '$1')
      segments.push({ text: label })
    }
    last = start + raw.length
  }
  if (last < text.length) segments.push({ text: text.slice(last) })
  return segments.filter(item => item.text.length > 0)
}

function hasPipe(line: string): boolean {
  let escaped = false
  for (const char of line) {
    if (char === '\\' && !escaped) { escaped = true; continue }
    if (char === '|' && !escaped) return true
    escaped = false
  }
  return false
}

function splitRow(line: string): string[] {
  let text = line.trim()
  if (text.startsWith('|')) text = text.slice(1)
  if (text.endsWith('|') && !text.endsWith('\\|')) text = text.slice(0, -1)
  const cells: string[] = []
  let current = ''
  for (let index = 0; index < text.length; index += 1) {
    const char = text[index]
    if (char === '\\' && text[index + 1] === '|') {
      current += '|'
      index += 1
      continue
    }
    if (char === '|') {
      cells.push(current.trim())
      current = ''
      continue
    }
    current += char
  }
  cells.push(current.trim())
  return cells
}

function isSeparator(line: string): boolean {
  if (!hasPipe(line)) return false
  const cells = splitRow(line)
  return cells.length > 0 && cells.every(cell => /^:?-{3,}:?$/.test(cell.trim()))
}

function isTableStart(lines: string[], index: number): boolean {
  return index + 1 < lines.length && hasPipe(lines[index]) && isSeparator(lines[index + 1])
}

function isHeading(line: string): boolean {
  return /^\s*#{1,6}\s+/.test(line)
}

function isListStart(line: string): boolean {
  return /^\s*(?:[-*+]|\d+\.)\s+/.test(line)
}

function isHr(line: string): boolean {
  return /^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/.test(line)
}

function listMarker(line: string): { ordered: boolean; content: string; depth: number } | null {
  const match = /^(\s*)([-*+]|\d+\.)\s+(.*)$/.exec(line)
  if (!match) return null
  return {
    ordered: /\d/.test(match[2]),
    content: match[3],
    depth: Math.min(1, Math.floor(match[1].length / 2)),
  }
}

export function parseMarkdown(markdown: string): MdBlock[] {
  const lines = String(markdown || '').replace(/\r\n/g, '\n').split('\n')
  const blocks: MdBlock[] = []
  let index = 0

  while (index < lines.length) {
    const line = lines[index]
    if (!line.trim()) { index += 1; continue }

    if (/^\s*```/.test(line)) {
      const lang = line.trim().replace(/^```/, '').trim()
      const body: string[] = []
      index += 1
      while (index < lines.length && !/^\s*```/.test(lines[index])) {
        body.push(lines[index])
        index += 1
      }
      if (index < lines.length) index += 1
      blocks.push({ type: 'code', lang, text: body.join('\n') })
      continue
    }

    const heading = /^\s*(#{1,6})\s+(.*)$/.exec(line)
    if (heading) {
      blocks.push({ type: 'heading', level: heading[1].length, segments: parseInline(heading[2].trim()) })
      index += 1
      continue
    }

    if (isTableStart(lines, index)) {
      const header = splitRow(line).map(parseInline)
      index += 2
      const rows: MdInline[][][] = []
      while (index < lines.length && lines[index].trim() && hasPipe(lines[index])) {
        const cells = splitRow(lines[index])
        const normalized = Array.from({ length: header.length }, (_, cellIndex) =>
          parseInline(cells[cellIndex] || ''))
        rows.push(normalized)
        index += 1
      }
      blocks.push({ type: 'table', header, rows })
      continue
    }

    const marker = listMarker(line)
    if (marker) {
      const ordered = marker.ordered
      const items: MdListItem[] = []
      while (index < lines.length) {
        const current = listMarker(lines[index])
        if (!current) break
        if (current.depth === 0 && current.ordered !== ordered) break
        items.push({ segments: parseInline(current.content), depth: current.depth })
        index += 1
      }
      blocks.push({ type: 'list', ordered, items })
      continue
    }

    if (/^\s*>/.test(line)) {
      const quoted: string[] = []
      while (index < lines.length && /^\s*>/.test(lines[index])) {
        quoted.push(lines[index].replace(/^\s*>\s?/, ''))
        index += 1
      }
      blocks.push({ type: 'quote', segments: parseInline(quoted.join('\n')) })
      continue
    }

    if (isHr(line)) {
      blocks.push({ type: 'hr' })
      index += 1
      continue
    }

    const paragraph: string[] = []
    while (index < lines.length) {
      const current = lines[index]
      if (!current.trim()) break
      if (paragraph.length && (
        isHeading(current) || isTableStart(lines, index) || listMarker(current)
        || /^\s*>/.test(current) || /^\s*```/.test(current) || isHr(current)
      )) break
      paragraph.push(current.trim())
      index += 1
    }
    blocks.push({ type: 'paragraph', segments: parseInline(paragraph.join('\n')) })
  }

  return blocks
}
