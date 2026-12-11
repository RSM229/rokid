import { config } from '../../config'
import { session } from '../../services/session'

interface PickedFile {
  attachmentId: number
  name: string
  size?: number
  url?: string
}

Page({
  data: { src: '' },

  onLoad(options: Record<string, string | undefined>) {
    const token = session.getToken()
    if (!token) {
      wx.reLaunch({ url: '/pages/login/index' })
      return
    }
    const conversationId = options.conversation_id || ''
    // token 放 #hash：不会随请求发到服务端，避免写进 nginx 访问日志
    this.setData({
      src: `${config.apiBaseUrl}/file-picker?conversation_id=${encodeURIComponent(conversationId)}#${encodeURIComponent(token)}`,
    })
  },

  /** H5 把已上传的附件句柄回传（wx.miniProgram.postMessage），这里交回打开本页的工作台 */
  onMessage(event: WechatMiniprogram.CustomEvent) {
    const raw = (event.detail as { data?: unknown })?.data
    const list = Array.isArray(raw) ? raw : (raw ? [raw] : [])
    const files: PickedFile[] = []
    for (const item of list) {
      const payload = item as { type?: string; files?: PickedFile[] }
      if (payload && payload.type === 'files' && Array.isArray(payload.files)) files.push(...payload.files)
    }
    if (!files.length) return
    const channel = this.getOpenerEventChannel?.()
    if (channel) channel.emit?.('picked', files)
  },

  onError(event: WechatMiniprogram.CustomEvent) {
    const message = String((event.detail as { errMsg?: string })?.errMsg || '')
    // 真机上最常见的原因是域名没加进「业务域名」白名单（开发者工具不校验）
    console.warn('[file-picker] web-view 加载失败:', message)
    wx.showModal({
      title: '文件选择页打不开',
      content: `请确认 ${config.apiBaseUrl} 已加入小程序后台的「业务域名」。${message ? `\n${message}` : ''}`,
      showCancel: false,
    })
  },
})
