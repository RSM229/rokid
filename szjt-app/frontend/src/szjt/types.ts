/**
 * 穗建通 APP 端 umSdk 类型声明（依据 framework_app_sdk.md，SDK v1.4.1）。
 *
 * 注意：这层声明刻意「宽」。穗建通文档只保证 config/ready 回调时序和
 * 通用 success/fail 参数约定，各业务方法字段以文档为准，允许后端字段增减。
 * 所有接口均通过 umSdk 对象调用，参数除自身字段外带 success/fail 回调，
 * 返回格式统一 { status, msg, data }（部分新接口直接平铺在 res 上，如 faceCompare）。
 */

export interface SdkEnvelope {
  status: string
  msg: string
  data: any
}

export interface SdkCallback<T> {
  success?: (res: T) => void
  fail?: (err?: any, reason?: string) => void
}

/** getSessionStorage 返回的框架会话信息 */
export interface SdkSession {
  tokenId: string
  userName: string
  mobile: string
  eid: string
  baseUrl: string
  userId: string
  platform: string
}

export interface UmSdk {
  /** 注入权限验证配置；所有 SDK 页面必须先 config，否则无法调用 */
  config(options?: any): void
  /** config 验证成功后的回调注册 */
  ready(callback: (bridge?: any) => void): void

  getToken(cb: SdkCallback<SdkEnvelope & { data: { token: string } }>): void
  getSessionStorage(cb: SdkCallback<SdkEnvelope & { data: Partial<SdkSession> }>): void
  reStartLogin(cb: SdkCallback<SdkEnvelope & { data: { token: string } }>): void
  logout(cb: SdkCallback<any>): void

  setNavigation(options: any & SdkCallback<any>): void
  openServerWindow(options: any & SdkCallback<any>): void
  openLink(options: any & SdkCallback<any>): void
  preRefresh(options: any & SdkCallback<any>): void

  getAlbumAuth(cb: SdkCallback<any>): void
  getCameraAuth(cb: SdkCallback<any>): void
  getLocationAuth(cb: SdkCallback<any>): void

  setH5Data(options: { key: string; value: string }): void
  getH5Data(key: string): Promise<any>

  getLocation(cb: SdkCallback<any>): void
  getIsVirtualPositioning(cb: SdkCallback<any>): void
  navigationto(options: any & SdkCallback<any>): void

  takePhoto(cb: SdkCallback<{ filePath: string }>): void
  fileUpload(options: any & SdkCallback<any>): void
  showPhotos(options: any & SdkCallback<any>): void
  savePhotoToAlbum(options: any & SdkCallback<any>): void
  scanFile(options: any & SdkCallback<any>): void
  fileDownLoadNew(options: any & SdkCallback<any>): void

  scanCodeCard(cb: SdkCallback<any>): void

  checkNfcEnable(cb: SdkCallback<any>): void
  startNfcScan(cb: SdkCallback<any>): void
  stopNfcScan(cb: SdkCallback<any>): void

  initTrack(options: { appCode: string; carrier?: 'CUCC' | 'CMCC'; apiBaseUrl?: string }): void
  startLocationTrack(options: any): Promise<any>
  stopLocationTrack(options?: any): Promise<any>
  isLocationTracking(): boolean
  reportLocationPoint(options: any): Promise<any>

  startSign(cb: SdkCallback<{ base64Image: string }>): void
  getSignaturePhoto(cb: SdkCallback<{ base64Image: string; signatureUrl: string }>): void

  getVerifyInfo(cb: SdkCallback<{ realName: string; gender: string; phone: string; userCode: string }>): void
  faceCompare(options: any & SdkCallback<any>): void

  checkBtEnable(options?: any & SdkCallback<any>): void
  getBtDeviceList(options: any & SdkCallback<any>): void
  connectToBtDevice(options: any & SdkCallback<any>): void

  getNetworkConnectType(cb: SdkCallback<any>): void
  call(options: any & SdkCallback<any>): void

  on(event: string, handler: (...args: any[]) => void): void
  off(event: string, handler: (...args: any[]) => void): void

  setCanInterceptBackKey(options: any & SdkCallback<any>): void
}

declare global {
  interface Window {
    umSdk: UmSdk | undefined
    AppSdk: any
  }
}

export {}
