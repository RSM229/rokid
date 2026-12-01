"""穗建通服务窗示例 App 后端入口。

启动：uvicorn app:app --host 0.0.0.0 --port 8800
文档：见仓库 README.md
"""

import os

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

load_dotenv(".env", override=False)  # 凭证从 backend/.env 读

import szjt_client as szjt

app = FastAPI(title="szjt-app backend", version="0.1.0")

# 开发期允许 Vite dev server 跨域；生产建议同域反向代理，收紧此配置
ALLOWED_ORIGINS = os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in ALLOWED_ORIGINS if o.strip()],
    allow_methods=["*"],
    allow_headers=["*"],
)


class SsoExchangeRequest(BaseModel):
    token: str


@app.get("/api/health")
def health():
    return {
        "code": 0,
        "msg": "ok",
        "data": {
            "credentials": szjt.credentials_configured(),
            "api_base": szjt.API_BASE,
        },
    }


@app.post("/api/sso/exchange")
def sso_exchange(req: SsoExchangeRequest):
    """前端 SDK getToken 拿到的框架 token 在此换本应用登录态。"""
    result = szjt.sso_exchange(req.token)
    if result.get("error"):
        return {"code": 5001, "msg": result["error"], "data": None}

    user = result["user"]
    app_token = szjt.issue_app_token(user.get("userId", ""))
    return {
        "code": 0,
        "msg": "登录成功" + ("（mock）" if result.get("mock") else ""),
        "data": {"app_token": app_token, "user": user},
    }


@app.post("/api/sso/logout")
def logout():
    # 示例应用无服务端会话注销需求（token 短期有效）；保留接口位
    return {"code": 0, "msg": "ok", "data": None}
