/**
 * API 客户端（穗建通服务窗 H5 版）。
 *
 * 401 处理吸取老 mobile-h5 的教训（摸底报告坑 1）：
 *   - 跳转路径必须带 base /szjt/（老工程跳 /login 错落到 web-admin）
 *   - 服务窗环境（umSdk 在）→ 静默重走 ssoExchange，不打扰用户
 *   - 非服务窗环境 → 跳登录页
 */
import { clearSession, getToken, ssoExchange } from '../szjt/auth'

export class ApiError extends Error {
  status: number
  constructor(message: string, status: number) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

function parseError(body: any, status: number): string {
  if (typeof body === 'string') return body
  var detail = body && body.detail
  if (typeof detail === 'string') return detail
  if (detail && Array.isArray(detail) && detail.length) {
    // FastAPI 422：字段校验失败，取人话最多的那条
    try {
      var first = detail[0]
      return (first.loc ? first.loc.join('.') + '：' : '') + (first.msg || '参数错误')
    } catch (e) { return '请求失败（' + status + '）' }
  }
  return '请求失败（' + status + '）'
}

let redirecting = false

function redirectToLogin() {
  if (redirecting) return
  redirecting = true
  window.location.replace('/szjt/login')
}

export function request<T>(path: string, options: { method?: string; data?: any } = {}): Promise<T> {
  var headers: Record<string, string> = { 'Content-Type': 'application/json' }
  var token = getToken()
  if (token) headers['Authorization'] = 'Bearer ' + token

  return fetch('/api' + path, {
    method: options.method || 'GET',
    headers: headers,
    body: options.data !== undefined ? JSON.stringify(options.data) : undefined
  }).then(function (r: Response) {
    if (r.status === 401) {
      // 服务窗环境：JWT 过期 → 静默重登（umSdk 换新 token）
      if (typeof window !== 'undefined' && window.umSdk) {
        clearSession()
        return ssoExchange().then(function () {
          return request<T>(path, options)  // 重登后重放一次
        })
      }
      clearSession()
      redirectToLogin()
      throw new ApiError('登录已过期', 401)
    }
    return r.json().then(function (body: any) {
      if (r.status >= 200 && r.status < 300) return body as T
      throw new ApiError(parseError(body, r.status), r.status)
    })
  })
}
