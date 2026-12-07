/** Agent 页纯文本格式化 helper（从 index.ts 拆出）。 */

export function formatMessageTime(value?: string | number | Date): string {
  const date = value == null ? new Date() : new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  const pad = (part: number) => String(part).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
}

/** 正则字面量转义（引用名里可能带括号/点号等） */
export function escapeRe(s: string): string {
  return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

/**
 * 统一清理「AI 输出把角标/标点拆行」造成的排版残留。
 *
 * AI 输出不可靠，形态五花八门（真机上都见过）：
 *   4. …我不编造\n[[1]]\n。              ← 角标和句号各占一行
 *   [[2]]2. 验收部位：…                 ← 角标跑到行首
 *   4. 工作内容三项：…\n[[2]]\n。        ← 又是拆行
 *   …\n°                                ← 孤立的小圆圈/标点
 *
 * 用「逐例打补丁」是修不完的，所以改成两条硬规则做统一兜底：
 *   A. 任何行都不许以角标开头（行首角标一律挪到上一行末尾）
 *   B. 任何行都不许只剩标点、或只剩角标（一律并回上一行）
 * 其余行一字不改：列表项、空行、缩进全部保留，避免再次挤乱格式。
 */
export function normalizeCiteArtifacts(text: string): string {
  const CITE_ONLY = /^(?:\[\[\d{1,3}\]\][ \t]*)+$/
  // 只含标点的行（含全角标点、引号、小圆圈等排版残留符号）
  const PUNCT_ONLY = /^[。，；：、！？…—－·•°º。）》】」』"'`\s]+$/
  const PUNCT_START = /^[。，；：、！？…—－·•°º）》】」』]/
  const CITE_LEADING = /^[ \t]*(?:\[\[\d{1,3}\]\][ \t]*)+/
  // 孤立的小圆圈/间隔符：纯排版噪音，直接丢掉
  const ORPHAN_SYMBOL = /^[°º·•]+$/
  const lines = text.split('\n')
  const out: string[] = []
  const lastNonEmpty = () => {
    let p = out.length - 1
    while (p >= 0 && out[p].trim() === '') p--
    return p
  }
  const appendToPrev = (piece: string, joiner = ' ') => {
    const p = lastNonEmpty()
    if (p < 0) return false
    out[p] = out[p].replace(/[ \t]+$/, '') + joiner + piece
    return true
  }
  for (const raw of lines) {
    let line = raw.replace(/[ \t]+$/, '')
    const wasNonEmpty = line.trim() !== ''
    // 规则 A：行首角标搬到上一行末尾（"[[2]]2. 验收部位" → "上一行 [[2]]" + "2. 验收部位"）
    const lead = CITE_LEADING.exec(line)
    if (lead) {
      if (appendToPrev(lead[0].replace(/[ \t]+/g, ''))) {
        line = line.slice(lead[0].length)
      } else {
        line = line.replace(CITE_LEADING, '') // 没有上一行可挂，直接去掉，别让行首出现角标
      }
    }
    // 角标被搬走后本行如果空了，不要留一个空行（否则列表项之间会冒出空行）
    if (wasNonEmpty && line.trim() === '') continue
    const trimmed = line.trim()
    // 纯符号噪音（孤立的 ° º · •）：直接丢弃，不并进句子
    if (trimmed && ORPHAN_SYMBOL.test(trimmed)) continue
    // 规则 B：只剩角标 / 只剩标点 → 并回上一行（标点紧贴，不补空格）
    if (trimmed && CITE_ONLY.test(trimmed)) {
      if (appendToPrev(trimmed.replace(/[ \t]+/g, ''))) continue
    } else if (trimmed && (PUNCT_ONLY.test(trimmed) || PUNCT_START.test(trimmed))) {
      if (appendToPrev(trimmed, '')) continue
    }
    out.push(line)
  }
  // 顺带把 3 个以上连续换行压成 1 个空行（超过一个空行在任何版式里都没意义）
  return out.join('\n').replace(/\n{3,}/g, '\n\n')
}

/** [[n]] → 上标数字（¹ ² ³ …）。用字符而不是 DOM 元素，见 splitMentionSegments 的说明。 */
const SUPERSCRIPT_DIGITS = ['⁰', '¹', '²', '³', '⁴', '⁵', '⁶', '⁷', '⁸', '⁹']
export function citeToSuperscript(num: string): string {
  return num
    .split('')
    .map(d => SUPERSCRIPT_DIGITS[Number(d)] ?? d)
    .join('')
}

