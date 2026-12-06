/**
 * 工作台 TTS 音频播放控制。
 *
 * 从 pages/agent/index.ts 抽出：
 * - 绑定 onEnded/onStop/onError；
 * - stop(updateState) 支持 onHide/onUnload 不 setData；
 * - play(url) 统一设置 speaking。
 */
interface AudioHost {
  setData(data: Record<string, unknown>): void
}

export interface AgentAudio {
  stop(updateState?: boolean): void
  play(url: string): void
}

let singleton: AgentAudio | null = null

export function getAgentAudio(host: AudioHost): AgentAudio {
  if (singleton) return singleton
  const player = wx.createInnerAudioContext()
  const setSpeaking = (value: boolean) => host.setData({ speaking: value })
  player.onEnded(() => setSpeaking(false))
  player.onStop(() => setSpeaking(false))
  player.onError(() => {
    setSpeaking(false)
    wx.showToast({ title: '音频播放失败', icon: 'none' })
  })
  singleton = {
    stop(updateState = true) {
      player.stop()
      if (updateState) setSpeaking(false)
    },
    play(url: string) {
      setSpeaking(true)
      player.src = url
      player.play()
    },
  }
  return singleton
}
