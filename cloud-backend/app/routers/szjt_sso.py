"""穗建通 SSO 正式接入（服务窗/待办跳转免登 + 穗建通手机号登录）。

三条登录路径（全部复用 miniprogram_auth._token_response 统一出口，
token 形态/权限合成/审批拦截与微信登录完全一致，前端拦截器零改动）：

  A. 待办跳转免登：用户在穗建通待办中心点待办 → 携 30 秒一次性 ticket
     跳转我方前端 → 前端立即 POST /api/szjt/sso/exchange {ticket}
     → 后端调穗建通 /api/open/todo/exchange 换 userId/phone
     → 本地命中账号发 token；未命中且开关开 → 建零权限裸号 + 回写绑定。

  B. 服务窗框架 token：穗建通 APP 内 H5（服务窗）经 umSdk.getToken()
     拿框架 token → POST /api/szjt/sso/exchange-framework {token}
     → 后端验登录凭证 + 查用户基本信息 → 同 A 后半。

  C. 穗建通手机号登录（小程序双登录第二入口）：手机号 + 穗建通侧验证
     → POST /api/szjt/sso/phone-login {phone}
     → 后端先问穗建通该手机号是否注册（3.2.4），是→发本地登录态。
     无短信成本；身份背书方为穗建通（区别于 SMS 验证码的自证）。

安全铁律：
  1. 自动建号（szjt_auto_provision）只信任穗建通侧验证过的手机号，
     绝不接受前端自报手机号直接开号。
  2. authInfos 里的身份证号等敏感字段只留在服务端 raw，永不透传前端。
  3. 超管/公司级账号命中时沿用 _token_response 的拦截口径
     （超管不许小程序端登录）——外部身份不构成越权旁路。
  4. 凭证未配置 → 503 明确提示找穗建通管理员（不静默 mock 空跑）。
"""
from __future__ import annotations

import logging
import secrets

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import get_db
from app.models.user import AUDIT_APPROVED, User, UserRole
from app.routers.auth import get_current_user, hash_password
from app.routers.miniprogram_auth import _token_response
from app.services.szjt_sso_client import (
    SzjtExchangeError,
    SzjtNotConfiguredError,
    SzjtUser,
    batch_sync_users,
    exchange_ticket,
    query_user_by_phone,
    verify_framework_token,
)

logger = logging.getLogger(__name__)
router = APIRouter()


class TicketExchangeRequest(BaseModel):
    ticket: str = Field(min_length=1, max_length=256)


class FrameworkTokenRequest(BaseModel):
    token: str = Field(min_length=1, max_length=2048)


class PhoneLoginRequest(BaseModel):
    phone: str = Field(min_length=11, max_length=20)


def _map_config_error(exc: SzjtNotConfiguredError) -> HTTPException:
    return HTTPException(status_code=503, detail=str(exc))


def _map_exchange_error(exc: SzjtExchangeError) -> HTTPException:
    # 票据过期/已使用等用户可自助理解的失败给 401；其余（签名/网络）给 502
    text = str(exc)
    if "票据" in text or "ticket" in text.lower() or "过期" in text:
        return HTTPException(
            status_code=401,
            detail="穗建通登录票据已失效（30 秒有效期），请回到穗建通待办中心重新打开",
        )
    return HTTPException(status_code=502, detail=text)


async def _upsert_szjt_user(
    szjt_user: SzjtUser, db: AsyncSession
) -> User:
    """穗建通身份 → 本地 User。

    命中链（按优先级）：
      1. szjt_user_code 精确命中（数据中台编码，唯一且稳定）
      2. platform_user_id = 穗建通 userId 命中
      3. phone 命中（穗建通 loginCredentials 默认即手机号）
    未命中且 szjt_auto_provision 开 → 建零权限裸用户（与微信注册路径 A
    同口径：org_role=None / project_id=None / AUDIT_APPROVED），
    随机强密码（用户走 /password 设密后才能 Web 登录），回写穗建通标识，
    并异步尝试 batch_sync_users 把关系同步回穗建通（待办推送的前置）。
    """
    code = (szjt_user.user_code or "").strip()
    uid = szjt_user.user_id or ""
    phone = (szjt_user.phone or "").strip()

    user: User | None = None
    if code:
        result = await db.execute(select(User).where(User.szjt_user_code == code))
        user = result.scalar_one_or_none()
    if user is None and uid:
        result = await db.execute(
            select(User).where(User.platform_user_id == uid)
        )
        user = result.scalar_one_or_none()
    if user is None and phone:
        result = await db.execute(select(User).where(User.phone == phone))
        user = result.scalar_one_or_none()

    if user is not None:
        # 回写穗建通标识（首次关联 / 换绑手机号后的漂移修复）
        dirty = False
        if uid and user.platform_user_id != uid:
            user.platform_user_id = uid
            dirty = True
        if code and user.szjt_user_code != code:
            user.szjt_user_code = code
            dirty = True
        if phone and not user.phone:
            user.phone = phone
            dirty = True
        if dirty:
            await db.flush()
        return user

    if not settings.szjt_auto_provision:
        raise HTTPException(
            status_code=403,
            detail="该穗建通用户在本系统无对应账号，请联系管理员创建后绑定",
        )
    if not phone and not uid:
        raise HTTPException(
            status_code=403,
            detail="穗建通返回的身份信息不足以创建账号（无手机号/用户ID）",
        )

    # username 生成：sz_<userId/phone>；撞名兜底加随机段（同 wechat-register 口径）
    base = f"szjt_{uid or phone}"
    username = base[:64]
    for _ in range(5):
        clash = await db.execute(select(User).where(User.username == username))
        if clash.scalar_one_or_none() is None:
            break
        username = f"{username[:56]}_{secrets.token_hex(3)}"
    else:
        raise HTTPException(status_code=409, detail="账号生成冲突，请稍后重试")

    user = User(
        username=username,
        password_hash=hash_password(secrets.token_urlsafe(16)),  # 本人未知，走 /password 设密
        real_name=(szjt_user.user_name or username)[:64],
        role=UserRole.INSPECTOR.value,   # 主岗占位；项目岗位由加入项目授予
        phone=phone or None,
        project_id=None,
        org_id=settings.registration_default_org_id,
        org_role=None,                  # SSO 建号绝不给公司级角色
        audit_status=AUDIT_APPROVED,    # 身份已由穗建通背书，注册即激活
        platform_user_id=uid or None,
        szjt_user_code=code or None,
    )
    db.add(user)
    await db.flush()
    logger.info(
        "穗建通 SSO 自动建号 user_id=%s username=%s szjt_uid=%s",
        user.id, user.username, uid,
    )

    # 回写穗建通（用户与服务窗关系绑定；待办推送的前置）。失败不阻塞登录
    # —— 同步可重试，登录体验优先。框架接口不可达时记 warning。
    if phone and settings.szjt_windows_id:
        try:
            await batch_sync_users([{
                "userName": (szjt_user.user_name or "用户")[:8],
                "phone": phone,
                "hasAddressBook": 0,
            }])
        except SzjtExchangeError as exc:
            logger.warning("穗建通用户回写同步失败（不影响登录，可重试）：%s", exc)
        except SzjtNotConfiguredError:
            pass  # 凭证未全（如仅 todo 侧），静默跳过回写
    return user


@router.post("/exchange")
async def sso_ticket_exchange(
    req: TicketExchangeRequest, db: AsyncSession = Depends(get_db)
):
    """路径 A：待办跳转 ticket 兑换本地登录态（免登核心）。"""
    try:
        szjt_user = await exchange_ticket(req.ticket)
    except SzjtNotConfiguredError as exc:
        raise _map_config_error(exc) from exc
    except SzjtExchangeError as exc:
        raise _map_exchange_error(exc) from exc
    user = await _upsert_szjt_user(szjt_user, db)
    await db.commit()
    response = await _token_response(user, db)
    response["login_source"] = "szjt_todo"
    response["szjt_todo"] = {
        "todo_id": szjt_user.todo_id,
        "business_type": szjt_user.business_type,
        "business_id": szjt_user.business_id,
    }
    return response


@router.post("/exchange-framework")
async def sso_framework_exchange(
    req: FrameworkTokenRequest, db: AsyncSession = Depends(get_db)
):
    """路径 B：服务窗框架 token 兑换（umSdk.getToken 的后端对端）。"""
    try:
        szjt_user = await verify_framework_token(req.token)
    except SzjtNotConfiguredError as exc:
        raise _map_config_error(exc) from exc
    except SzjtExchangeError as exc:
        raise _map_exchange_error(exc) from exc
    user = await _upsert_szjt_user(szjt_user, db)
    await db.commit()
    response = await _token_response(user, db)
    response["login_source"] = "szjt_framework"
    return response


@router.post("/phone-login")
async def sso_phone_login(
    req: PhoneLoginRequest, db: AsyncSession = Depends(get_db)
):
    """路径 C：穗建通手机号登录（小程序双登录第二入口）。

    与短信验证码登录的本质区别：短信是用户自证（能收码即声称是本人），
    本入口是穗建通平台背书（3.2.4 确认该手机号在框架注册过）。
    因此不放随机新手机号开号 —— 穗建通查无此号直接 404 口径拒绝。
    """
    if not settings.szjt_phone_login_enabled:
        raise HTTPException(status_code=403, detail="穗建通手机号登录未开启")
    phone = req.phone.strip()
    try:
        szjt_user = await query_user_by_phone(phone)
    except SzjtNotConfiguredError as exc:
        raise _map_config_error(exc) from exc
    except SzjtExchangeError as exc:
        raise _map_exchange_error(exc) from exc
    if szjt_user is None:
        raise HTTPException(
            status_code=404,
            detail="该手机号未在穗建通平台注册，无法使用穗建通登录（可改用短信验证码登录）",
        )
    user = await _upsert_szjt_user(szjt_user, db)
    await db.commit()
    response = await _token_response(user, db)
    response["login_source"] = "szjt_phone"
    return response


@router.get("/status")
async def szjt_status(
    user: User = Depends(get_current_user),
) -> dict:
    """当前账号的穗建通绑定状态（「我的-账号安全」页展示用）。"""
    user_code = (user.szjt_user_code or "").strip()
    derived = ""
    if not user_code and user.platform_user_id:
        derived = f"UC{user.platform_user_id}"
    return {
        "configured": bool(settings.szjt_app_key and settings.szjt_app_secret),
        "auto_provision": settings.szjt_auto_provision,
        "phone_login_enabled": settings.szjt_phone_login_enabled,
        "bound": bool(user.platform_user_id or user.szjt_user_code),
        "szjt_user_id": user.platform_user_id,
        "szjt_user_code": user_code or derived,
        "user_code_source": "stored" if user_code else ("derived" if derived else "none"),
    }
