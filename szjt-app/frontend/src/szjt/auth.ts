import { initSdk } from './sdk'
import type { UmSdk, SdkSession } from './types'

/**
 * SSO 登录桥。
 *
 * 时序（framework_intro.md 2.1）：
 *   H5(SDK getToken) -> 本后端 /api/sso/exchange {token}
 *   -> 后端带 CheckSum 签名调穗建通框架 API 验登录凭证/查用户信息
 *   -> 命中本地用户则签发 app_token（mock 阶段直接造）
 *   -> 前端落 localStorage，进入业务页
 */

export interface AppUser {
  userId: string
  userName: string
  phone: string
  account: string
  avatar: string
  source: 'szjt' | 'mock'
}

const TOKEN_KEY = 'szjt_app_token'
const USER_KEY = 'szjt_app_user'

export function getToken(): string {
  try { return window.localStorage.getItem(TOKEN_KEY) || '' } catch (e) { return '' }
}
export function getUser(): AppUser | null {
  try {
    var raw = window.localStorage.getItem(USER_KEY)
    return raw ? JSON.parse(raw) : null
  } catch (e) { return null }
}
export function saveSession(token: string, user: AppUser) {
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
  user?: AppUser
  detail?: any
}

/** 发起 SSO：SDK 取框架 token -> 后端交换。开发环境无 SDK 时走后端 mock。 */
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
          fetch('/api/sso/exchange', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ token: frameworkToken })
          })
            .then(function (r: any) { return r.json() })
            .then(function (body: any) {
              if (body && body.code === 0) {
                saveSession(body.data.app_token, body.data.user)
                resolve({ ok: true, message: body.msg || '登录成功', user: body.data.user, detail: body.data })
              } else {
                reject(new Error(body && body.msg ? body.msg : 'SSO 交换失败'))
              }
            })
            .catch(function (err: any) { reject(err) })
        },
        fail: function (err: any, reason: string) {
          reject(new Error('SDK getToken 失败：' + (reason || JSON.stringify(err))))
        }
      })
    })
  })
}

/** SDK 会话信息（token 不走它，仅用于展示框架侧用户名/手机号等） */
export function fetchSdkSession(sdk: UmSdk): Promise<Partial<SdkSession>> {
  return new Promise(function (resolve) {
    sdk.getSessionStorage({
      success: function (res: any) { resolve((res && res.data) || {}) },
      fail: function () { resolve({}) }
    })
  })
}
