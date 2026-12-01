import { initSdk } from './sdk'
import type { UmSdk } from './types'

/**
 * SSO 登录桥（监理通生产版）。
 *
 * 时序（framework_intro.md 2.1）：
 *   H5(umSdk.getToken) → POST /api/szjt/sso/exchange-framework {token}
 *   → 后端带 CheckSum 签名调穗建通框架 API 验登录凭证/查用户信息
 *   → 命中链（szjt_user_code → platform_user_id → phone）→ 发监理通 JWT
 *   → 前端落 localStorage，进业务页
 *
 * 与 szjt-app 演示版的本质区别：token 是监理通 JWT（后端
 * _token_response 出口，权限/审批口径与微信登录同构），不是内存 session；
 * 后端未配凭证时 503（无 mock 后门）。
 */

const TOKEN_KEY = 'gdjl_szjt_token'
const USER_KEY = 'gdjl_szjt_user'

export interface GdjlUser {
  user_id: number
  username: string
  real_name: string
  role: string
  project_id?: number | null
  project_name?: string | null
  permissions?: string[]
  login_source?: string
}

export function getToken(): string {
  try { return window.localStorage.getItem(TOKEN_KEY) || '' } catch (e) { return '' }
}
export function getUser(): GdjlUser | null {
  try {
    var raw = window.localStorage.getItem(USER_KEY)
    return raw ? JSON.parse(raw) as GdjlUser : null
  } catch (e) { return null }
}
export function saveSession(token: string, user: GdjlUser) {
  try {
    window.localStorage.setItem(TOKEN_KEY, token)
    window.localStorage.setItem(USER_KEY, JSON.stringify(user))
  } catch (e) { /* 隐私模式等场景忽略 */ }
}
export function clearSession() {
  try {
    window.localStorage.removeItem(TOKEN_KEY)
    window.localStorage.removeItem(USER_KEY)
  } catch (e) { /* ignore */ }
}

export interface SsoResult {
  ok: boolean
  message: string
  user?: GdjlUser
}

/** 发起 SSO：SDK 取框架 token → 后端兑换监理通 JWT。 */
export function ssoExchange(): Promise<SsoResult> {
  return initSdk().then(function (sdk: UmSdk) {
    return new Promise<SsoResult>(function (resolve, reject) {
      sdk.getToken({
        success: function (res: any) {
          var frameworkToken = res && res.data && res.data.token
          if (!frameworkToken) {
            reject(new Error('SDK 返回 token 为空'))
            return
          }
          fetch('/api/szjt/sso/exchange-framework', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ token: frameworkToken })
          })
            .then(function (r: Response) {
              if (r.status === 503) {
                // 后端凭证未配置：指引文案后端已给，这里透传
                return r.json().then(function (b: any) {
                  throw new Error(b && b.detail ? b.detail : '穗建通对接未配置（503）')
                })
              }
              return r.json()
            })
            .then(function (body: any) {
              // FastAPI HTTPException detail 直接是 {detail: "..."}，成功是 token 响应体
              if (body && body.access_token) {
                var user: GdjlUser = {
                  user_id: body.user_id,
                  username: body.username,
                  real_name: body.real_name,
                  role: body.role,
                  project_id: body.project_id,
                  project_name: body.project_name,
                  permissions: body.permissions || [],
                  login_source: body.login_source
                }
                saveSession(body.access_token, user)
                resolve({ ok: true, message: '登录成功', user: user })
              } else {
                throw new Error(body && body.detail ? body.detail : 'SSO 交换失败')
              }
            })
            .catch(function (err: any) { reject(err) })
        },
        fail: function (err: any, reason?: string) {
          reject(new Error('SDK getToken 失败：' + (reason || JSON.stringify(err))))
        }
      })
    })
  })
}
