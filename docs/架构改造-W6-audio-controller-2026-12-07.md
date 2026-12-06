# W6 第一刀：前端音频播放 controller（2026-12-07）

## 1. 目标

前端第一个安全模块：把 `pages/agent/index.ts` 里的全局
`wx.createInnerAudioContext()` 播放逻辑收进 `pages/agent/audio.ts`。

不做录音 `initRecorder` 的拆分（它与页面 send/upload 队列深度耦合）。

## 2. 改动

新模块 `pages/agent/audio.ts`：

```ts
getAgentAudio(host): {
  stop(updateState?: boolean): void
  play(url: string): void
}
```

- 绑定 `onEnded/onStop/onError`；
- `stop(false)` 用于 onHide/onUnload，不 setData；
- `play(url)` 统一设置 `speaking`；
- 单例，页面生命周期内复用。

`index.ts`：

- 删除全局 `player`；
- `initRecorder` 用 `getAgentAudio(this)` 绑定；
- closeOverlay/startRecord/speakText 改用 `getAgentAudio(this).stop()`；
- onHide/onUnload 用 `stop(false)`；
- speakText 用 `getAgentAudio(this).play(url)`。

替换后：

```
player. 引用 = 0
```

## 3. 规模

```
index.ts 7650 → 7635（-15）
audio.ts 新增 37
```

## 4. 验证

```
npx --no-install tsc -p tsconfig.json --noEmit
通过（改动前后均无输出）
```

- 没有跑微信开发者工具 e2e（依赖本机 devtools/自动化端口）；
- 行为保持：onHide/onUnload 不 setData，其余 stop 置 speaking=false。

## 5. 风险

- controller 是单例，绑定首个页面实例；当前 agent 页单实例，若未来多实例需改；
- 未通过 e2e 验证真实播放；
- 小程序需重新编译/上传才生效，本轮只改源码；
- 录音仍与页面强耦合。

## 6. 下一刀

W6 继续：

1. 拆 progress/stream 事件处理（较独立）；
2. 拆 inline review/forms；
3. 最后才拆录音/发送；
4. 每步 tsc + 手工/e2e 场景。
