"""水印服务路由 — 跨平台字体、GPS、天气、隐患标识

2026-12-07 改版：水印版式复刻「今日水印相机」工程卡片（蓝头项目名 / 白底
字段行 / 蓝底监理单位），天气源切换为 Open-Meteo（公开接口，无需 key）；
原和风天气保留为有 key 时的备选。
"""
import io
import time
import hashlib
import platform
from datetime import datetime
from pathlib import Path
from typing import Optional, List

import httpx
from fastapi import APIRouter, UploadFile, File, Form, Depends, HTTPException
from fastapi.responses import StreamingResponse
from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import get_db
from app.models.user import Project
from app.routers.auth import get_current_user
from app.services.media_validation import assert_valid_image
# 卡片渲染与天气获取的唯一真源在 watermark_service（与 /media/images 钩子共用）
from app.services.watermark_service import get_font_path, render_watermark_card, fetch_weather_auto

router = APIRouter()

# 上传口防护口径与 hazard._read_valid_image 对齐（2026-11-18 第 9 轮）：
# 此前三个上传口无大小/类型/数量校验，登录用户可传超大或任意文件
# 直接读进内存，造成内存与磁盘填充 DoS。
_WM_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
_WM_MAX_PHOTOS = 20


async def _read_valid_photo(image: UploadFile, *, allow_missing: bool = False) -> bytes:
    """读取并校验一张现场照片：扩展名白名单 + 大小上限 + Pillow 魔数解析。

    ``allow_missing``：批量口遇到空文件跳过而不是 400（保持原有行为，
    单文件口仍是 400）。
    """
    ext = Path(image.filename or "").suffix.lower()
    if ext and ext not in _WM_IMAGE_EXTS:
        raise HTTPException(status_code=400, detail="仅支持 jpg、png、webp 图片")
    image_bytes = await image.read(settings.max_image_bytes + 1)
    await image.close()
    if not image_bytes:
        if allow_missing:
            return b""
        raise HTTPException(status_code=400, detail="图片为空")
    if len(image_bytes) > settings.max_image_bytes:
        raise HTTPException(status_code=413, detail="图片超过大小限制")
    assert_valid_image(image_bytes)
    return image_bytes


async def fetch_weather(lat: Optional[float], lon: Optional[float], city: Optional[str]) -> str:
    """天气：Open-Meteo 优先（无需 key），和风 key 兜底。委托 watermark_service。"""
    if lat and lon:
        return await fetch_weather_auto(float(lat), float(lon))
    return ""


def _wm_ellipsize(draw: ImageDraw.Draw, text: str, font, max_w: int) -> str:
    """按像素宽度截断文本，超出补「…」。"""
    if not text:
        return ""
    if draw.textlength(text, font=font) <= max_w:
        return text
    out = text
    while out and draw.textlength(out + "…", font=font) > max_w:
        out = out[:-1]
    return (out + "…") if out else ""


def _wm_label(label: str) -> str:
    """标签字距：单位工程 → 单 位 工 程（两字词不加空隙）。"""
    return " ".join(list(label))


def _apply_watermark_to_image(
    image_bytes: bytes,
    project_name: str = "",
    supervisor: str = "",
    section: str = "",
    location: str = "",
    weather: str = "",
    hazard_flag: str = "",
    unit_work: str = "",
    content: str = "",
    supervision_unit: str = "",
) -> bytes:
    """叠加工程水印卡（渲染真源在 watermark_service.render_watermark_card）。"""
    return render_watermark_card(
        image_bytes,
        project_name=project_name,
        supervisor=supervisor,
        unit_project=unit_work,
        section=section,
        location=location,
        work_content=content,
        weather=weather,
        hazard_flag=hazard_flag,
        supervision_unit=supervision_unit,
    )


@router.get("/weather")
async def get_weather(
    lat: float, lon: float, user: dict = Depends(get_current_user),
) -> dict:
    """水印相机取景天气：坐标 → Open-Meteo（无 key）/和风兜底，与正式盖章同源。

    供小程序水印相机页实时显示天气（走自家域名，避免小程序侧配 open-meteo 白名单）。
    相机页在登录后使用；鉴权可避免匿名刷外部天气额度。
    """
    _ = user
    return {"weather": await fetch_weather_auto(float(lat), float(lon))}


@router.post("/apply")
async def apply_watermark(
    image: UploadFile = File(...),
    project_name: str = Form(""),
    supervisor: str = Form(""),
    section: str = Form(""),
    location: str = Form(""),
    weather: str = Form(""),
    hazard_flag: str = Form(""),
    unit_work: str = Form(""),
    content: str = Form(""),
    supervision_unit: str = Form(""),
    lat: Optional[float] = Form(None),
    lon: Optional[float] = Form(None),
    # 水印预览（小程序拍照确认链路）：project_id 与正式盖章同源取项目信息；
    # preview=True 时落盘文件带 preview_wm_ 前缀，且顺手清理 2 小时前的旧预览图
    project_id: Optional[int] = Form(None),
    preview: bool = Form(False),
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """为图片叠加工程水印卡

    水印字段：项目名称（头部）、单位工程 / 施工区域 / 施工内容 / 监理人员 /
    拍摄时间（服务端时间）/ 天气（Open-Meteo 按 GPS 自动获取，或手动传入）/
    隐患标识；底部为监理单位。值缺省的字段整行跳过。
    """
    image_bytes = await _read_valid_photo(image)

    # 项目信息与正式盖章（/media/images）同源：按 project_id 从库取，显式传参优先
    if project_id is not None and (not project_name or not supervision_unit):
        project = await db.get(Project, project_id)
        if project is not None:
            project_name = project_name or project.name
            supervision_unit = supervision_unit or (project.supervision_unit or "")

    # 自动获取天气（Open-Meteo 优先，无需 key）
    if not weather and (lat or lon):
        weather = await fetch_weather(lat, lon, None)

    # 叠加水印
    try:
        watermarked = _apply_watermark_to_image(
            image_bytes,
            project_name=project_name,
            supervisor=supervisor or getattr(user, "real_name", "") or "",
            section=section,
            location=location,
            weather=weather,
            hazard_flag=hazard_flag,
            unit_work=unit_work,
            content=content,
            supervision_unit=supervision_unit,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))

    # 保存水印图（preview 预览图带前缀，便于批量清理）
    if preview:
        uploads = settings.upload_dir
        now_ts = time.time()
        for old in uploads.glob("preview_wm_*.jpg"):
            try:
                if now_ts - old.stat().st_mtime > 2 * 3600:
                    old.unlink(missing_ok=True)
            except OSError:
                pass
        img_name = f"preview_wm_{int(time.time())}_{hashlib.md5(watermarked).hexdigest()[:8]}.jpg"
    else:
        img_name = f"wm_{int(time.time())}_{hashlib.md5(watermarked).hexdigest()[:8]}.jpg"
    img_path = settings.upload_dir / img_name
    img_path.write_bytes(watermarked)

    return {
        "watermarked_url": f"/uploads/{img_name}",
        "project_name": project_name,
        "supervisor": supervisor,
        "section": section,
        "location": location,
        "weather": weather,
        "hazard_flag": hazard_flag,
        "timestamp": datetime.now().isoformat(),
    }


@router.post("/apply-stream")
async def apply_watermark_stream(
    image: UploadFile = File(...),
    project_name: str = Form(""),
    supervisor: str = Form(""),
    section: str = Form(""),
    location: str = Form(""),
    weather: str = Form(""),
    hazard_flag: str = Form(""),
    unit_work: str = Form(""),
    content: str = Form(""),
    supervision_unit: str = Form(""),
    user: dict = Depends(get_current_user),
):
    """叠加水印并直接返回图片流（不保存）"""
    image_bytes = await _read_valid_photo(image)

    try:
        watermarked = _apply_watermark_to_image(
            image_bytes,
            project_name=project_name,
            supervisor=supervisor or getattr(user, "real_name", "") or "",
            section=section,
            location=location,
            weather=weather,
            hazard_flag=hazard_flag,
            unit_work=unit_work,
            content=content,
            supervision_unit=supervision_unit,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))

    return StreamingResponse(
        io.BytesIO(watermarked),
        media_type="image/jpeg",
        headers={"Content-Disposition": "inline; filename=watermarked.jpg"},
    )


@router.post("/upload-photos")
async def upload_photos(
    photos: List[UploadFile] = File(...),
    module: str = Form("inspection"),  # inspection/acceptance/witness/hazard
    project_name: str = Form(""),
    section_name: str = Form(""),
    user: dict = Depends(get_current_user),
):
    """批量上传现场识别照片（带水印）

    用于现场识别模块，自动为每张照片添加水印并保存。
    """
    if not photos:
        raise HTTPException(status_code=400, detail="没有上传任何照片")
    if len(photos) > _WM_MAX_PHOTOS:
        raise HTTPException(
            status_code=400, detail=f"单次最多上传 {_WM_MAX_PHOTOS} 张照片"
        )

    results = []
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    for i, photo in enumerate(photos):
        image_bytes = await _read_valid_photo(photo, allow_missing=True)
        if not image_bytes:
            continue

        # 自动添加水印（前端已添加，这里可以再次处理或直接保存）
        try:
            watermarked = _apply_watermark_to_image(
                image_bytes,
                project_name=project_name or "广东监理示范工程",
                supervisor=user.real_name,
                section=section_name,
            )
        except RuntimeError as exc:
            results.append({
                "filename": photo.filename,
                "url": None,
                "module": module,
                "timestamp": now_str,
                "error": str(exc),
            })
            continue

        # 保存水印图
        img_name = f"camera_{module}_{int(time.time())}_{i}_{hashlib.md5(watermarked).hexdigest()[:8]}.jpg"
        img_path = settings.upload_dir / img_name
        img_path.write_bytes(watermarked)

        results.append({
            "filename": img_name,
            "url": f"/uploads/{img_name}",
            "module": module,
            "timestamp": now_str,
        })

    return {
        "uploaded_count": len(results),
        "photos": results,
        "module": module,
    }
