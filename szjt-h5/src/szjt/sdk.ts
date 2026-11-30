import type { UmSdk } from './types'

/**
 * 穗建通 umSdk 加载与就绪管理。
 *
 * 关键事实（framework_app_sdk.md）：
 * 1. SDK 脚本 https://sjt.gz-szcj.com/appsdk/appsdk.min.js（UMD），window.umSdk 为实例。
 * 2. 调试必须在穗建通 APP 内进行 —— 独立浏览器/微信里 SDK 不生效。
 * 3. 必须先 umSdk.config() 再 umSdk.ready(cb)，ready 之后才可调用业务方法。
 * 4. loadScript 用 callback 而非 Promise/async —— 保持 ES2015 产物纪律（源码里也别用 async）。
 */

export const APP_SDK_URL = 'https://sjt.gz-szcj.com/appsdk/appsdk.min.js'

export interface SdkEnv {
  sdkReady: boolean
  inSzjtApp: boolean
  sdkLoaded: boolean
  loadError: string
}

let loadPromise: Promise<UmSdk> | null = null

function loadScript(src: string): Promise<void> {
  return new Promise(function (resolve, reject) {
    var script = document.createElement('script')
    script.src = src
    script.async = true
    script.onload = function () { resolve() }
    script.onerror = function () {
      reject(new Error('SDK 脚本加载失败：' + src))
    }
    document.head.appendChild(script)
  })
}

/** 传入全局等待函数：等 window.umSdk 出现（UMD 加载后同步可用，这里只做兜底轮询） */
function waitForGlobal(timeoutMs: number): Promise<UmSdk> {
  return new Promise(function (resolve, reject) {
    var started = Date.now()
    var timer = setInterval(function () {
      if (window.umSdk) {
        clearInterval(timer)
        resolve(window.umSdk)
      } else if (Date.now() - started > timeoutMs) {
        clearInterval(timer)
        reject(new Error('umSdk 全局对象未出现（当前不在穗建通 APP 环境中？）'))
      }
    }, 100)
  })
}

/**
 * 加载 SDK 并走 config -> ready 流程。
 * 重复调用返回同一 Promise（单例）。
 */
export function initSdk(): Promise<UmSdk> {
  if (loadPromise) return loadPromise
  loadPromise = (function () {
    var existing = document.querySelector('script[data-szjt-sdk="1"]')
    var loadStep = existing
      ? Promise.resolve()
      : loadScript(APP_SDK_URL).then(function () { return null })
    return loadStep
      .then(function () { return waitForGlobal(3000) })
      .then(function (sdk) {
        return new Promise<UmSdk>(function (resolve, reject) {
          var settled = false
          var timeout = setTimeout(function () {
            if (!settled) {
              settled = true
              // ready 未在限时内触发：可能不在穗建通 APP 内。仍返回 sdk 供调试面板试探调用。
              resolve(sdk)
            }
          }, 8000)
          try {
            sdk.config({})
            sdk.ready(function () {
              if (!settled) {
                settled = true
                clearTimeout(timeout)
                resolve(sdk)
              }
            })
          } catch (e) {
            clearTimeout(timeout)
            reject(e)
          }
        })
      })
      .catch(function (err) {
        // 失败也复位，允许重试
        loadPromise = null
        throw err
      })
  })()
  return loadPromise
}

/** 当前是否在穗建通 APP WebView 中（SDK 注入即视为 APP 环境） */
export function isInSzjtApp(): boolean {
  return !!window.umSdk
}

/** 把回调式 SDK 方法包装成 Promise（供 async 外壳使用，但源码不用 async 语法） */
export function promisify<T>(fn: (cb: { success: (r: T) => void; fail: (e?: any, r?: string) => void }) => void): Promise<T> {
  return new Promise(function (resolve, reject) {
    fn({
      success: function (res) { resolve(res) },
      fail: function (err, reason) { reject(reason || err || new Error('SDK 调用失败')) }
    })
  })
}
