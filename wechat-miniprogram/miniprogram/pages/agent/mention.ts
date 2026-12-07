/** Agent 消息里的 @引用/来源角标分段（从 index.ts 拆出）。 */
import { citeToSuperscript, escapeRe, normalizeCiteArtifacts } from './text'

export interface MentionLike {
  name?: string
}

export interface MentionSegment {
  kind: 'text' | 'mention'
  value: string
  token?: string
}

/** 来源角标 [[n]]；页面其它地方需要同一正则时从这里取。 */
export const CITE_MARK_RE = /\[\[(\d{1,3})\]\]/g

/** 引用 token 的「显示名」：用户要求气泡与输入框里都只显示名字，
 *  去掉 @[ ] 外壳（例：@[资料库 监理日志] → 监理日志）。 */
export function mentionDisplayName(token: string): string {
  const inner = token.replace(/^@\[资料库(?:检索)?\s*/, '').replace(/\]$/, '')
  return inner.trim()
}

/** 把消息文本切成「普通文字 / 引用」片段，供气泡渲染。 */
export function splitMentionSegments(
  rawText: string,
  mentions?: MentionLike[],
): MentionSegment[] {
  const text = normalizeCiteArtifacts(rawText).replace(CITE_MARK_RE, (_m, d: string) =>
    citeToSuperscript(d),
  )
  const segments: MentionSegment[] = []
  const names = (mentions || [])
    .map(m => m.name)
    .filter((n): n is string => Boolean(n && n.trim()))
    .sort((a, b) => b.length - a.length)
  const alternatives = ['@\\[资料库(?:检索)?\\s[^\\]]*\\]']
  if (names.length) alternatives.push(`@?(?:${names.map(escapeRe).join('|')})`)
  const re = new RegExp(alternatives.join('|'), 'g')
  let cursor = 0
  for (const match of text.matchAll(re)) {
    const start = match.index ?? 0
    if (start > cursor) segments.push({ kind: 'text', value: text.slice(cursor, start) })
    const raw = match[0]
    if (raw.startsWith('@[')) {
      segments.push({ kind: 'mention', value: mentionDisplayName(raw), token: raw })
    } else {
      const name = raw.replace(/^@/, '')
      segments.push({ kind: 'mention', value: name, token: `@[资料库 ${name}]` })
    }
    cursor = start + raw.length
  }
  if (cursor < text.length) segments.push({ kind: 'text', value: text.slice(cursor) })
  return segments
}
