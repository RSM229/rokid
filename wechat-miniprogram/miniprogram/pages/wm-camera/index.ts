// 工程水印相机：取景框内实时渲染水印卡，快门后把照片交回工作台走预览确认链路
import { request } from '../../services/request'
import { ensurePrivacy } from '../../utils/privacy'

interface WmInit {
  projectName?: string
  supervisor?: string
  supervisionUnit?: string
  section?: string
  content?: string
  location?: string
}

Page({
  data: {
    authOk: false,
    flash: 'off' as string,
    projectName: '',
    supervisor: '',
    supervisionUnit: '',
    section: '',
    content: '',
    location: '',
    weather: '',
    shotTime: '',
  },

  cameraContext: null as WechatMiniprogram.CameraContext | null,
  timer: 0 as ReturnType<typeof setInterval> | 0,
  channel: (null as unknown) as WechatMiniprogram.EventChannel | null,
  taking: false,

  onLoad() {
    const ch = this.getOpenerEventChannel() as WechatMiniprogram.EventChannel
    this.channel = ch || null
    if (ch && typeof ch.on === 'function') {
      ch.on('wmInit', (payload: WmInit) => {
        // 只合并有值字段：监理单位可能由 agent 页异步补发，不能覆盖已填内容
        const patch: Partial<Record<keyof WmInit, string>> = {}
        if (payload.projectName) patch.projectName = payload.projectName
        if (payload.supervisor) patch.supervisor = payload.supervisor
        if (payload.supervisionUnit) patch.supervisionUnit = payload.supervisionUnit
        if (payload.section) patch.section = payload.section
        if (payload.content) patch.content = payload.content
        if (payload.location) patch.location = payload.location
        this.setData(patch as Record<string, string>)
      })
    }
    this.checkAuth()
    this.tick()
    this.timer = setInterval(() => this.tick(), 1000)
    this.fetchGpsWeather()
  },

  onUnload() {
    if (this.timer) clearInterval(this.timer)
  },

  tick() {
    const now = new Date()
    const p = (n: number) => String(n).padStart(2, '0')
    this.setData({
      shotTime: `${now.getFullYear()}.${p(now.getMonth() + 1)}.${p(now.getDate())} ${p(now.getHours())}:${p(now.getMinutes())}`,
    })
  },

  checkAuth() {
    wx.getSetting({
      success: (res) => {
        if (res.authSetting['scope.camera']) {
          this.setData({ authOk: true })
        } else if (res.authSetting['scope.camera'] === false) {
          this.setData({ authOk: false })
        } else {
          // 未询问过：首次进入 camera 组件会自动弹授权
          this.setData({ authOk: true })
        }
      },
      fail: () => this.setData({ authOk: true }),
    })
  },

  onOpenSetting() {
    wx.openSetting({ success: () => this.checkAuth() })
  },

  onFlash() {
    this.setData({ flash: this.data.flash === 'off' ? 'on' : 'off' })
  },

  /** 天气跟位置走：未选址时用当前定位坐标；选址后用所选地点坐标重新取（与正式盖章同源） */
  async fetchGpsWeather() {
    try {
      const allowed = await ensurePrivacy('位置信息用于为现场照片添加拍摄地点和天气水印，')
      if (!allowed) return
      const loc = await new Promise<{ latitude: number; longitude: number }>((resolve, reject) =>
        wx.getLocation({ type: 'gcj02', success: resolve, fail: reject }))
      this.loadWeather(loc.latitude, loc.longitude)
    } catch { /* 定位失败天气留空，不阻塞取景 */ }
  },

  async loadWeather(lat: number, lon: number) {
    try {
      const res = await request<{ weather: string }>(`/watermark/weather?lat=${lat}&lon=${lon}`)
      if (res.weather) this.setData({ weather: res.weather })
    } catch { /* 天气拉失败留空 */ }
  },

  /** 地图选址：选完的地点名实时显示在水印卡「地点」行，天气随所选坐标刷新 */
  onChooseLocation() {
    wx.chooseLocation({
      success: (res) => {
        const name = res.name || res.address || ''
        if (name) this.setData({ location: name })
        if (res.latitude && res.longitude) this.loadWeather(res.latitude, res.longitude)
      },
      fail: () => { /* 用户取消或未授权定位 */ },
    })
  },

  /** 施工区域/施工内容：cover-view 里放不了输入框，用可输入弹窗填写 */
  onEditField(e: WechatMiniprogram.TouchEvent) {
    const key = e.currentTarget.dataset.key as 'section' | 'content'
    if (key !== 'section' && key !== 'content') return
    wx.showModal({
      title: key === 'section' ? '施工区域' : '施工内容',
      editable: true,
      placeholderText: '可留空',
      success: (res) => {
        if (!res.confirm) return
        this.setData({ [key]: (res.content || '').trim() } as Record<string, string>)
      },
    })
  },

  onShutter() {
    if (this.taking) return
    if (!this.cameraContext) this.cameraContext = wx.createCameraContext()
    this.taking = true
    this.cameraContext.takePhoto({
      quality: 'high',
      success: (res) => {
        this.channel?.emit('wmPhotoTaken', {
          tempPath: res.tempImagePath,
          location: this.data.location,
          weather: this.data.weather,
          section: this.data.section,
          content: this.data.content,
        })
        wx.navigateBack()
      },
      fail: (err) => {
        this.taking = false
        wx.showToast({ title: err.errMsg || '拍摄失败，请重试', icon: 'none' })
      },
    })
  },

  onCancel() {
    wx.navigateBack()
  },
})
