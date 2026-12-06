/**
 * 本地历史存储的轻量序列化。
 *
 * 只剥离可再生的渲染字段：blocks / segments。
 * 保留 markdown 原文，重新加载时由 withMarkdownBlocks 重建结构；
 * 不要删 markdown，否则只剩 cleanMarkdown 后的纯文本，表格/列表结构会丢。
 */
export type StorageMessageLike = Record<string, unknown>;

export function compactMessageForStorage<T extends object>(message: T): T {
  const next = { ...message } as StorageMessageLike;
  delete next.blocks;
  delete next.segments;
  return next as T;
}

export function compactMessagesForStorage<T extends object>(messages: T[]): T[] {
  return messages.map(compactMessageForStorage);
}
