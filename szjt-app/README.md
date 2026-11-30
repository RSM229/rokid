# 穗建通服务窗示例应用（szjt-app）

对接「穗建通统一应用集成框架」的可直接落地骨架：**H5 服务窗前端 + SSO 交换后端**。

## 是什么

一个 Vue 3 H5 应用，部署后把主页 URL 提交穗建通管理员注册为**服务窗**，即可在穗建通 APP 内运行，
走完 `umSdk config → ready → getToken → 后端验签换用户` 的完整 SSO 链路，并提供全部 SDK 能力的可视化演示面板。

> 穗建通没有原生 SDK（aar/jar）。`umSdk` 是穗建通 APP 注入到自己 WebView 的 JSBridge，
> 所以「对接 SDK 的 app」唯一形态就是 H5 服务窗 —— 本工程即该形态。

```
frontend/   Vue3 + Vite（ES2015 产物，X5 老内核兼容）+ hash 路由
backend/    FastAPI：CheckSum(SHA1) 签名 / 框架 API 调用 / mock 双模式
```

## 快速开始

### 1. 后端

```powershell
cd backend
pip install -r requirements.txt
copy .env.example .env     # 凭证未下发可不改，默认 mock
uvicorn app:app --host 0.0.0.0 --port 8800
```

### 2. 前端

```powershell
cd frontend
npm install
npm run dev                 # http://localhost:5173，/api 已代理到 8800
```

浏览器直接打开 → 登录页提示「SDK 未就绪」→ 点单点登录 → 走 mock 用户进入首页。
SDK 能力面板在非 APP 环境调用会记录失败原因 —— 这是预期行为（文档红线：调试必须在 APP 内）。

### 3. 上架联调（拿到凭证后）

1. `backend/.env` 填入 `SZJT_APP_KEY / SZJT_APP_SECRET / SZJT_WINDOWS_ID`，`SZJT_API_BASE` 按需切生产
2. `npm run build`，dist/ 部署到 HTTPS 域名（穗建通要求安全上下文）
3. 把部署 URL + LOGO 提交穗建通管理员注册服务窗，用户在穗建通 APP 内打开即真实 SSO

## ES2015 红线自检

构建后必须全为 0（老内核白屏防线）：

```powershell
Select-String -Path dist/assets/*.js -Pattern 'async [a-zA-Z(]' | Measure-Object -Line
Select-String -Path dist/assets/*.js -Pattern '\?\.[a-zA-Z(]'  | Measure-Object -Line
Select-String -Path dist/assets/*.js -Pattern '\?\?'            | Measure-Object -Line
```

工程内已做的事：`build.target: 'es2015'` + `@vitejs/plugin-legacy`（Chrome >= 49）+ 源码全程不用
`async/await`、`?.`、`??` 语法。

## SSO 时序

```
穗建通APP WebView 打开服务窗(本 H5)
  └─ umSdk.config() → umSdk.ready()
  └─ umSdk.getToken() ──────────────► 框架 token
  └─ POST /api/sso/exchange {token} ─► FastAPI
        ├─ POST {API_URI}/yjy/external/open/get/windows/loginCredentials   (验 token 归属)
        ├─ GET  {API_URI}/yjy/external/open/get/user/basic/info/by/token   (取 userId/phone)
        ├─ 命中本地账号 → 签发 app_token → 前端 localStorage
        └─ 未命中     → 建号 + 3.2.2 批量同步绑定（示例留口，未实现建库）
```

框架 API 地址：测试 `http://183.6.48.123:30680`，生产 `http://sjt.gz-szcj.com:8000`。
签名头：`Nonce / CurTime / AppKey / CheckSum=SHA1(AppSecret+Nonce+CurTime)`。

## 已覆盖的 SDK 能力（演示面板）

| 分组 | 接口 |
|---|---|
| 身份 | getToken / getSessionStorage / reStartLogin / logout |
| 导航 | setNavigation / preRefresh / openLink / openServerWindow |
| 拍照文件 | takePhoto / fileUpload / scanFile / fileDownLoadNew / showPhotos / savePhotoToAlbum / scanCodeCard |
| 定位轨迹 | getLocation / getIsVirtualPositioning / navigationto / reportLocationPoint / startLocationTrack / stopLocationTrack |
| 硬件 | startSign / getSignaturePhoto / NFC 三接口 / 蓝牙三接口 / faceCompare / getVerifyInfo |
| 杂项 | getNetworkConnectType / call / setH5Data / 权限系列 |

## 未做（按需扩展）

- 真实用户库与 JWT（当前内存会话，重启失效）
- 3.2.2 用户批量同步的实际调用（`backend/szjt_client.py` 里 `batch_sync_users` 已实现可直接调）
- 监理业务页（如需复用监理通页面，参考 `../mobile-h5`）
- 统一待办 / 21 类数据采集接口（另一套凭证体系，见 `../文档/穗建通SDK文档/supervision_data_api.md`）

## 凭证占位说明

`AppKey / AppSecret / windowsId` 必须向穗建通管理员申请，无自助入口。
未配置时后端自动 mock（登录页与首页均会标注「mock 登录」），联调完删掉 mock 分支即可。
