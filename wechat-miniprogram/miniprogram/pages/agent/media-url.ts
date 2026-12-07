/** 媒体 URL 拼接（纯函数，便于单测）。 */
const CONTROLLED_PREFIXES = ['/uploads/', '/exports/', '/media/attachment/']

export function buildMediaUrl(path: string, apiBaseUrl: string, token = ''): string {
  if (!path) return ''
  const normalized = path.startsWith('/') ? path : `/${path}`
  const apiBase = apiBaseUrl.replace(/\/$/, '')
  // /media/attachment 是 FastAPI 的 /api/media 路由；/uploads、/exports 是站点根。
  const base = normalized.startsWith('/media/attachment/')
    ? apiBase
    : apiBase.replace(/\/api$/, '')
  const url = base + normalized
  if (token && CONTROLLED_PREFIXES.some(prefix => normalized.startsWith(prefix))) {
    return `${url}${url.includes('?') ? '&' : '?'}access_token=${encodeURIComponent(token)}`
  }
  return url
}

/** 刷新历史全 URL 的 access_token；兼容旧缓存把 /media/attachment 漏掉 /api 的地址。 */
export function refreshMediaTokenValue(url: string, token = ''): string {
  if (!url) return ''
  const normalized = url.replace(
    /^(https?:\/\/[^/]+)\/media\/attachment\//,
    '$1/api/media/attachment/',
  )
  const clean = normalized.replace(/[?&]access_token=[^&]*/g, '')
  const controlled = CONTROLLED_PREFIXES.some(prefix => clean.includes(prefix))
  if (!token || !controlled) return clean
  return `${clean}${clean.includes('?') ? '&' : '?'}access_token=${encodeURIComponent(token)}`
}
