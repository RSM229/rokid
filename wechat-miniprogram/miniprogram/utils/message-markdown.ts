/**
 * 消息级 Markdown 装饰器：把原文解析成块，text 保留纯文本兜底。
 * 只处理 assistant；所有 setData 消息入口统一调用，避免发送/历史路径不一致。
 */
import { cleanMarkdown } from './markdown'
import { parseMarkdown, type MdBlock, type MdInline } from './markdown-blocks'

export interface MarkdownMessageLike {
  role: string
  text?: string
  markdown?: string
  blocks?: MdBlock[]
}

export type MdTableView = Extract<MdBlock, { type: 'table' }> & {
  totalRows: number
  visibleRows: MdInline[][][]
  expandable: boolean
  expanded: boolean
}

export function withMarkdownBlocks<T extends MarkdownMessageLike>(message: T): T {
  if (message.role !== 'assistant' || !message.text) return message
  if (message.markdown && Array.isArray(message.blocks)) return message
  const markdown = message.markdown || message.text
  const blocks = parseMarkdown(markdown).map((block): MdBlock => {
    if (block.type !== 'table') return block
    const table: MdTableView = {
      ...block,
      totalRows: block.rows.length,
      visibleRows: block.rows.slice(0, 8),
      expandable: block.rows.length > 8,
      expanded: false,
    }
    return table
  })
  return { ...message, markdown, blocks, text: cleanMarkdown(markdown) }
}
