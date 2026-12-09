/**
 * 小程序 Agent 回执动作命令协议。
 *
 * 后端 actions 里的「点击跳页 / 确认提案」在聊天 UI 中统一用字符串指令表达：
 *   - navigate:<url>
 *   - confirm-proposal:<id>
 *
 * 之前这些前缀散落在 pages/agent/index.ts 的多个 map/startsWith 分支里；
 * 集中到这里，页面只负责调用构造函数与解析器。
 */
export const NAVIGATE_PREFIX = 'navigate:'
export const CONFIRM_PROPOSAL_PREFIX = 'confirm-proposal:'
export const AGENT_UNDO_PREFIX = 'agent-undo:'
export const AGENT_CHIP_PREFIX = 'agent-chip:'
export const ATTACH_PHOTO_PREFIX = 'attach-photo:'
export const GEN_DOC_PREFIX = 'gen-doc:'
export const WORK_FIELD_MANUAL_PREFIX = 'work-field-manual:'
export const WORK_FIELD_PREFIX = 'work-field:'
export const WORK_GUIDE_PREFIX = 'work-guide:'
/** 2026-12-09 主页五入口（旁站/巡视/验收/见证/问题）：点卡片后在消息框
 *  插入「超链接标题 + 灰色提示」的引导消息。 */
export const WORK_ENTRY_PREFIX = 'work-entry:'

export const SHOW_FORM_COMMAND = 'show-form'
export const JOIN_PROJECT_COMMAND = 'join-project'
export const WORK_PHOTO_NOW_COMMAND = 'work-photo-now'
export const WORK_PHOTO_SKIP_COMMAND = 'work-photo-skip'

export function commandValue(command: string, prefix: string): string {
  return command.slice(prefix.length)
}

export function navigateCommand(url: string | undefined | null): string {
  return `${NAVIGATE_PREFIX}${url || ''}`
}

export function confirmProposalCommand(id: number | string): string {
  return `${CONFIRM_PROPOSAL_PREFIX}${id}`
}

export type AgentCommand =
  | { kind: 'navigate'; url: string }
  | { kind: 'confirm-proposal'; id: number }
  | null

export function parseAgentCommand(command: string): AgentCommand {
  if (command.startsWith(NAVIGATE_PREFIX)) {
    const url = command.slice(NAVIGATE_PREFIX.length).trim()
    return url ? { kind: 'navigate', url } : null
  }
  if (command.startsWith(CONFIRM_PROPOSAL_PREFIX)) {
    const id = Number(command.slice(CONFIRM_PROPOSAL_PREFIX.length))
    return Number.isFinite(id) && id > 0 ? { kind: 'confirm-proposal', id } : null
  }
  return null
}
