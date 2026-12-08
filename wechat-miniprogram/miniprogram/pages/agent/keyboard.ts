/** 键盘避让纯计算：视口已缩小多少，就从原始键盘高度里扣掉多少。 */
export function computeKeyboardInset(
  rawHeight: number,
  baseWindowHeight: number,
  currentWindowHeight: number,
): number {
  const raw = Math.max(0, Math.round(Number(rawHeight) || 0))
  const base = Math.max(0, Math.round(Number(baseWindowHeight) || 0))
  const current = Math.max(0, Math.round(Number(currentWindowHeight) || 0))
  const shrink = Math.max(0, base - current)
  return Math.max(0, raw - shrink)
}
