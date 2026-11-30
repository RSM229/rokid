/**
 * 穗建通 SSO 登录服务（后端 /api/szjt/sso/**）。
 *
 * 三条路径（后端 szjt_sso.py，全部走 miniprogram _token_response 出口，
 * 响应结构与微信登录 /miniprogram/auth/login 完全同构 —— persistLogin 直用）：
 *   1. ticket 兑换：从穗建通待办中心跳转携带（服务通知/分享参数 ticket）
 *   2. 框架 token：穗建通 APP 服务窗 H5 用（小程序端不适用，预留接口）
 *   3. 手机号登录：双登录第二入口（穗建通背书手机号，无短信成本）
 */
import { request } from './request'
import { session } from './session'
import type { LoginResponse } from './auth'

function persistLogin(data: LoginResponse): void {
  if (!data.access_token || !data.user_id || !data.username || !data.real_name || !data.role) {
    throw new Error('登录响应不完整')
  }
  session.save(data.access_token, {
    user_id: data.user_id,
    username: data.username,
    real_name: data.real_name,
    role: data.role,
    org_role: data.org_role,
    project_id: data.project_id,
    project_name: data.project_name,
    permissions: data.permissions || [],
    must_change_password: Boolean(data.must_change_password),
  })
}

/** 穗建通待办跳转 ticket 兑换（30 秒一次性，收到立即换，不缓存不转发）。 */
export async function ssoTicketExchange(ticket: string): Promise<LoginResponse> {
  const data = await request<LoginResponse>('/szjt/sso/exchange', {
    method: 'POST',
    auth: false,
    data: { ticket },
  })
  if (data.access_token) persistLogin(data)
  return data
}

/** 穗建通手机号登录（该手机号须已在穗建通平台注册，平台侧背书身份）。 */
export async function szjtPhoneLogin(phone: string): Promise<LoginResponse> {
  const data = await request<LoginResponse>('/szjt/sso/phone-login', {
    method: 'POST',
    auth: false,
    data: { phone },
  })
  if (data.access_token) persistLogin(data)
  return data
}

export interface SzjtStatus {
  configured: boolean
  auto_provision: boolean
  phone_login_enabled: boolean
  bound: boolean
  szjt_user_id: string | null
  szjt_user_code: string
  user_code_source: 'stored' | 'derived' | 'none'
}

/** 当前账号穗建通绑定状态（账号安全页展示）。 */
export function getSzjtStatus(): Promise<SzjtStatus> {
  return request<SzjtStatus>('/szjt/sso/status')
}
