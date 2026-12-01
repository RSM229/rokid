# 监理通 × 穗建通 SSO + umPCSdk 接入可行性

> 日期：2026-11-19
> 依据：`framework_intro.md`（统一应用集成框架接入指引）、`framework_web_sdk.md`（PC SDK v1.0.0）、`workbench_web_sdk.md`（工作台 SDK v1.5.0）
> 结论先行：**技术上可行，但是"监理通被嵌进穗建通当服务窗"的方向，不是"小程序跳穗建通登录"。对现有独立微信小程序几乎无改造价值，除非愿意新增一条 H5 服务窗链路。**

## 〇、纠正一个此前的错误说法

此前说"可以跳穗建通 SSO 拿登录态"——读完时序图后确认**方向反了**：

- 穗建通的 SSO 是**框架内 SSO**：用户先登录穗建通 APP/PC，进入某个"服务窗"（=第三方嵌入的 H5），SDK 从框架环境里取出 token 交给第三方。
- 不存在"第三方主动跳到穗建通登录页、回调拿 code"这种标准 OAuth 授权码流程。文档里的时序第一步就是"SDK getToken"，前提是页面已经跑在穗建通框架内。
- 因此：`umPCSdk.getData('token')` 只有在**监理通 H5 被作为服务窗加载进穗建通**时才有值；独立小程序里调它永远是空。

## 一、两套 SDK 再确认

| SDK | 环境 | token 来源 | 对监理通 |
|---|---|---|---|
| APP 端 `umSdk` | 穗建通 APP WebView 注入 | APP 原生 | ❌ 硬件能力（人脸/签名/NFC/蓝牙/轨迹）拿不到 |
| PC/工作台 `umPCSdk` | 浏览器 H5（`<script src="http://sjt.gz-szcj.com:8000/pcsdk/pcsdk.min.js">`，实测 200/78KB）+ 框架内 | `getToken()`/`getData('token')` | ⚠️ 纯 JS 可用，但必须有穗建通框架登录态 |

`umPCSdk` 接口：`getToken()` `getUserInfo()` `getData(key)` `setData()` `openServerWindow()` `openLink()` `logout()` + 事件监听。全部 HTTP/存储，无原生依赖。

跨域部署时甚至不用引 SDK：`workbench_web_sdk.md` 第一章明确，跨域时直接从 URL 参数解析 `projectCode`/`userCode`/`positionName`/`enterpriseCode`/`projectCategory` 等上下文（生产平台域名 `http://portal.gz-szcj.com:8000`）。

## 二、如果决定接，完整步骤

### 阶段 1：注册第三方服务窗（阻塞项，必须人工）

1. 联系穗建通管理员，注册第三方应用 + 服务窗。
2. 拿到三件凭证：`AppKey`、`AppSecret`、`windowsId`（文档示例 `519031479275884544`）。
3. 提供服务窗域名、开发环境地址、测试环境地址，让平台在 Gateway 配 CORS 白名单（跨域部署必须；同域部署免配）。
4. 决定用户同步方式：
   - 批量同步：调 `3.2.2 用户批量同步`，先把手下用户灌进框架；
   - 或让用户自己在穗建通 APP 注册，进服务窗时再按需同步。

### 阶段 2：H5 服务窗改造（新增链路，不动现有小程序）

1. 做一个监理通 H5 页面，部署在已配 CORS 的域名下（或与平台同域，通过 Nginx 代理）。
2. 页面里引 `pcsdk.min.js`，构建产物语法底线 **ES2015 / Chrome 49+**（老设备 X5 内核约 Chrome 66，Vite 默认 ES2020 会白屏——`framework_web_sdk.md` 明确警告）。
3. 进页面时 `const token = umPCSdk.getData('token')` 或 `getToken()`，拿到框架 token。
4. 把 token 传给监理通后端。

### 阶段 3：后端 SSO 校验（三个开放 API）

公共鉴权头（框架 OpenAPI 统一签名，与采集 API 不同）：

```
Nonce    : 随机数，≤36 字符
CurTime  : UTC 秒级时间戳（字符串）
AppKey   : 框架分配
CheckSum : SHA1(AppSecret + Nonce + CurTime)，小写十六进制
Content-Type: application/json
Authorization: 用户 token   （部分接口需要）
```

API 地址前缀 `{API_URI}`：测试 `http://183.6.48.123:30680`，生产 `http://sjt.gz-szcj.com:8000`（**真实值，文档给了**）。

后端拿到 token 后的三步：

1. **验凭证**：`POST {API_URI}/yjy/external/open/get/windows/loginCredentials`
   - body `{"windowsId": "..."}`，头带 `Authorization: token`
   - 返回 `loginCredentials`（默认用户手机号，示例 `18126779558`）。
   - 作用：确认这个 token 确实属于本服务窗，并拿到用于匹配本地账号的凭证（手机号）。
2. **查用户**（当本地无此手机号、需建号时）：`GET {API_URI}/yjy/external/open/get/user/basic/info/by/token`
   - 头 `Authorization: token`
   - 返回 `userId` / `phone` / `userName` / `account` / `avatar` / `authInfos`（统一认证信息，`authType=0/1` 是 AES 加密串，key 就是用户 token；`authType=2` 支付宝实名，含 `faceAuthStatus` 人脸认证状态）。
   - 🔴 `authInfos` 里可能带身份证号 —— 只用于内部实名判定，不得进任何用户可见文案（沿用监理通"不复述识别值"铁律）。
3. **建用户并绑定**：本地建号后调 `3.2.2 用户批量同步`，把用户与服务窗关系绑定。若本地已有该手机号，直接签发监理通 token，SSO 成功。

反向也可用：`GET /yjy/external/open/get/user/basic/info?phone=xxx` 按手机号查框架用户（3.2.4）。

### 阶段 4：登录后能用上什么

拿到框架登录态 + `umPCSdk` 后，监理通 H5 可用：

- `getUserInfo()` 直接取当前框架用户；
- `openServerWindow()` 跳其它服务窗；
- `getData/setData` 与平台交换项目/岗位上下文（配合工作台 SDK 的 URL 参数解析）；
- 调 3.4.1 `POST /yjy/external/open/im/sendAppMsg` 以服务窗身份给用户发 IM 消息（可与开放 API 指南里的"统一待办"联动）。

## 三、关键限制与风险

1. **方向限制（最大）**：这套只在"监理通 H5 被嵌进穗建通"时成立。现有独立微信小程序、Rokid 眼镜链路**都不在穗建通框架里**，用不上。等于要新维护一条 H5 服务窗链路。
   - **小程序本身不能被嵌成服务窗**：服务窗的注册物料就是"服务窗主页 URL + LOGO"，SSO 时序里的第三方前端是 H5，APP 端 SDK 的 `openServerWindow/openLink` 跳的也都是 URL。微信小程序没有可被外部 WebView 加载的 URL，不存在"把小程序塞进服务窗"的选项。
   - **本项小程序是原生 TS**（`wechat-miniprogram/package.json` 只有 `miniprogram-api-typings`，无 uni-app/Taro/Vue），不能一键编译出 H5。但**已有独立的现成 H5**（见下条），无需重写 UI。
   - 微信开放平台的 `URL Link`/小程序码只能在微信内打开；穗建通 APP 若要拉起小程序需其自行集成微信 openSDK，主动权不在监理通，且即便拉起也不构成"服务窗"、拿不到框架 token。不在可选项内。
1b. **现成 H5 可直接当服务窗（关键修正）**：`D:\rokid\rokid\mobile-h5` 是 Vue 3 + Vite 7 手机端，29 个页面（影像/文书/隐患/工作记录/巡检/台账/任务/规范库/登录注册），与小程序功能基本对齐，`dist/` 已有构建产物。`vite.config.ts` 已设 `build.target: 'es2015'`，**老内核白屏坑已提前规避**。所以服务端窗是**纯复用现有 H5**，只写一个"穗建通票据 → 监理通 token"的 SSO 桥接层，UI 不用重写。
   - 桥接点：① 入口读 URL 参数 `loginCredentials` 或调 app-sdk `getToken()` → 换 userId/phone；② 手机号映射监理通用户 → 调后端登录接口换 `access_token` 写入 `localStorage`（复用现有 `auth.ts` 的 `token/mobileUser/mobilePermissions` 机制，不改登录态）；③ 注意 `api/client.ts` 的 axios 401 会 `location.replace('/login')`，服务窗 WebView 内需避免触发。
2. **凭证阻塞**：AppKey/AppSecret/windowsId 必须由穗建通管理员下发，文档无自助申请入口。
3. **老内核白屏 —— 已规避**：`mobile-h5/vite.config.ts` 已显式 `build.target: 'es2015'`，满足穗建通 X5 老内核底线；仍建议联调时做一次无头截图验证。
4. **CORS**：跨域部署需平台在网关加白名单，联调前先确认；优先同域 Nginx 代理。
5. **实名信息合规**：`authInfos` 含身份证等敏感字段，仅内部判定，禁止复述到界面/日志。
6. **与数据采集 API 无关**：SSO/PCSDK 是应用框架通道；21 类监理数据上报走 `tenantgz/e-api/ods/push` 是另一套（凭证、地址都不同）。两条通道互不相通，别指望用框架 token 调采集 API。

## 四、结论与建议

- **值得接吗**：如果目标是"让监理通用户免登录、复用穗建通身份与待办/IM"，且愿意做一条 H5 服务窗，则可行——框架 API 地址、签名算法、接口字段文档都齐全，没有占位符阻塞（与采集 API 不同）。
- **不值得接吗**：如果目标只是"让现有小程序用户用人脸/NFC/签名"，这条路帮不上——那些是 APP 端 `umSdk` 硬件能力，框架 SSO 拿不到。
- **建议**：先把"是否需要 H5 服务窗形态"作为产品决策定下来；定接再做阶段 1（注册拿凭证），凭证到手后阶段 2-3 可并行开发（都是纯 HTTP，可自测签名）。

## 五、可直接抄的接口清单

| 用途 | 方法 | 路径 | 关键参数 |
|---|---|---|---|
| 验登录凭证 | POST | `/yjy/external/open/get/windows/loginCredentials` | body `windowsId`；头 `Authorization: token` |
| 按 token 查用户 | GET | `/yjy/external/open/get/user/basic/info/by/token` | 头 `Authorization: token` |
| 按手机号查用户 | GET | `/yjy/external/open/get/user/basic/info?phone=` | 公用头；无 Authorization |
| 批量同步用户 | — | 见 `framework_intro.md` 3.2.2 | 用户与服务窗绑定 |
| 查同步失败数据 | — | 见 3.2.3 | — |
| 用户解绑服务窗 | — | 见 3.2.5 | — |
| 发 IM 应用消息 | POST | `/yjy/external/open/im/sendAppMsg` | 见 3.4.1 |
| 公共签名 | — | `SHA1(AppSecret+Nonce+CurTime)` | 头 `Nonce`/`CurTime`/`AppKey`/`CheckSum` |

`{API_URI}` 测试 `http://183.6.48.123:30680`，生产 `http://sjt.gz-szcj.com:8000`。
