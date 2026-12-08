"""水印服务 - 供工作记录等模块复用

2026-12-07 改版：图片水印升级为「今日水印相机」工程卡片版式（蓝头项目名 /
白底字段行 / 蓝底监理单位），天气源 Open-Meteo（公开接口，无需 key），和风
保留为有 key 时的备选。卡片渲染为本模块唯一真源，routers/watermark 与
routers/media（/media/images 拍照盖章钩子）共用。
"""
import asyncio
import io
import logging
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
import platform
import httpx
from PIL import Image, ImageDraw, ImageFont

logger = logging.getLogger(__name__)

# Open-Meteo 公开接口：无需 key
_OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
# 水印头 logo（可选）：放 app/assets/wm_logo.png 即自动启用
_WM_LOGO_PATH = Path(__file__).resolve().parents[1] / "assets" / "wm_logo.png"
# 完整徽标（GC 图形 + 广东建设监理 + 英文小字，按设计图合成的竖排白底版）：
# 存在时优先于 wm_logo.png 使用，logo 下方不再另画小字行
_WM_LOGO_FULL_PATH = Path(__file__).resolve().parents[1] / "assets" / "wm_logo_full.png"


def get_font_path(size: int = 24) -> ImageFont.FreeTypeFont:
    """跨平台获取中文字体（唯一真源，供 watermark router 复用）。

    优先级：文泉驿（wqy，体积最小、覆盖常用中文）→ Noto/思源 CJK（覆盖更全）。

    ❗ 若系统中没有任何可用的中文字体，直接抛异常，而不是静默回退到
    ``ImageFont.load_default()``——默认字体没有中文字形，会画出一堆方块，
    反而更难察觉配置缺失。
    """
    system = platform.system()
    # 🔴 项目自带字体优先：随代码目录发布（容器内即 bind mount 的 /app/app/fonts），
    #    不依赖系统包，`docker compose up -d --force-recreate` 重建容器也不会丢。
    #    教训（2026-10-13 生产 500）：重建容器后系统字体被清空、镜像又未重建，
    #    所有水印接口集体 RuntimeError；而 app/fonts/simhei.ttf 明明在，只是原先没被查找。
    _bundled = [
        Path(__file__).resolve().parents[1] / "fonts" / "simhei.ttf",
        Path(__file__).resolve().parents[1] / "fonts" / "wqy-zenhei.ttc",
    ]
    candidates = {
        "Windows": [
            "C:/Windows/Fonts/msyh.ttc",
            "C:/Windows/Fonts/simhei.ttf",
        ],
        "Darwin": [
            "/System/Library/Fonts/PingFang.ttc",
            "/System/Library/Fonts/STHeiti Medium.ttc",
            "/Library/Fonts/Arial Unicode.ttf",
        ],
        "Linux": [
            "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
            "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/SourceHanSansSC/SourceHanSansSC-Regular.otf",
        ],
    }
    for path in [*_bundled, *candidates.get(system, [])]:
        if Path(path).exists():
            try:
                return ImageFont.truetype(str(path), size)
            except Exception:
                continue
    raise RuntimeError(
        "未找到可用的中文字体，无法为水印渲染中文。"
        "请把中文字体放到 backend 的 app/fonts/（如 simhei.ttf），"
        "或安装 fonts-wqy-zenhei（Debian: apt-get install fonts-wqy-zenhei）"
        "或 fonts-noto-cjk 后重试。"
    )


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
    """标签字距：单位工程 → 单 位 工 程。"""
    return " ".join(list(label))


def render_watermark_card(
    image_bytes: bytes,
    project_name: str = "",
    supervisor: str = "",
    unit_project: str = "",
    section: str = "",
    location: str = "",
    work_content: str = "",
    weather: str = "",
    hazard_flag: str = "",
    supervision_unit: str = "",
) -> bytes:
    """在图片上叠加工程水印卡（复刻「今日水印相机」版式）。

    版式：蓝色头部（完整徽标「GC 图形+广东建设监理+英文」+ 项目名）→ 白底字段行（单位工程 / 施工区域 /
    施工内容 / 监理人员 / 地点 / 拍摄时间 / 天气 / 隐患标识，值缺省的行整行
    跳过）→ 蓝色底部（监理单位，右下角不放角标）。第三方「今日水印·
    真实可验·防伪」角标属别家防伪标识，一律不仿冒。
    """
    img = Image.open(io.BytesIO(image_bytes))
    if img.mode != "RGB":
        img = img.convert("RGB")
    draw = ImageDraw.Draw(img)
    width, height = img.size

    # ── 尺寸体系：以卡片宽为基准等比缩放（卡片约占照片宽一半，固定左下角）──
    card_w = max(280, min(int(width * 0.5), 900))
    pad = max(12, int(card_w * 0.045))
    band_h = max(70, int(card_w * 0.13))          # 底部蓝条高
    cap_h = max(24, int(band_h * 0.34))           # 头部 logo 下的小字行高
    header_h = band_h + cap_h                     # 头部比底部高一截（logo + 小字）
    row_h = max(52, int(card_w * 0.095))          # 字段行高
    font_title = get_font_path(max(20, int(band_h * 0.40)))
    font_row = get_font_path(max(16, int(row_h * 0.42)))
    font_brand = get_font_path(max(14, int(band_h * 0.28)))
    font_cap = get_font_path(max(12, int(band_h * 0.20)))

    BLUE = (17, 84, 158)
    WHITE = (255, 255, 255)
    BLACK = (25, 25, 25)

    # ── 组装字段行：值缺省整行跳过 ──
    now = datetime.now().strftime("%Y.%m.%d %H:%M")
    rows: list = []  # (label, value, danger)
    for label, value in (
        ("单位工程", unit_project),
        ("施工区域", section),
        ("施工内容", work_content),
        ("监理人员", supervisor),
        ("地点", location),
        ("拍摄时间", now),
        ("天气", weather),
    ):
        if str(value or "").strip():
            rows.append((_wm_label(label), str(value).strip(), False))
    if hazard_flag.strip():
        rows.append((_wm_label("隐患"), hazard_flag.strip(), True))

    total_h = header_h + row_h * len(rows) + band_h
    card_x = max(12, int(width * 0.03))  # 左下角：左边距约 3%
    card_y = height - total_h - max(16, int(height * 0.03))

    # ── 蓝色头部：完整徽标（图形+中文+英文一体）+ 项目名 ──
    draw.rectangle([card_x, card_y, card_x + card_w, card_y + header_h], fill=BLUE)
    title = project_name.strip() or "工程现场记录"
    full_logo = None
    if _WM_LOGO_FULL_PATH.exists():
        try:
            full_logo = Image.open(_WM_LOGO_FULL_PATH).convert("RGB")
        except Exception:
            full_logo = None
    if full_logo is not None:
        # 完整徽标路径：白底徽标块按原图比例整体缩放，占满头部高度，无小字行
        badge_h = header_h - max(8, int(band_h * 0.14))
        badge_y = card_y + (header_h - badge_h) // 2
        lw, lh = full_logo.size
        badge_w = max(1, int(badge_h * lw / lh))
        logo = full_logo.resize((badge_w, badge_h))
        draw.rectangle([card_x + pad, badge_y, card_x + pad + badge_w, badge_y + badge_h], fill=WHITE)
        img.paste(logo, (card_x + pad, badge_y))
        draw = ImageDraw.Draw(img)  # paste 后重建 Draw
        title_y = card_y + (header_h - font_title.size * 1.2) / 2 - font_title.size * 0.1
    else:
        # 兜底路径：仅有图形 logo（或无图），徽标块 + 下方白字小字
        badge_h = int(band_h * 0.62)
        badge_y = card_y + (band_h - badge_h) // 2
        badge_w = int(badge_h * 2.6)
        if _WM_LOGO_PATH.exists():
            try:
                logo = Image.open(_WM_LOGO_PATH).convert("RGBA")
                logo_w, logo_h = logo.size
                scale = min(badge_w / logo_w, badge_h / logo_h)
                logo = logo.resize((max(1, int(logo_w * scale)), max(1, int(logo_h * scale))))
                draw.rectangle([card_x + pad, badge_y, card_x + pad + badge_w, badge_y + badge_h], fill=WHITE)
                img.paste(logo, (card_x + pad + (badge_w - logo.size[0]) // 2,
                                 badge_y + (badge_h - logo.size[1]) // 2), logo)
                draw = ImageDraw.Draw(img)  # paste 后重建 Draw
            except Exception:
                draw.text((card_x + pad, badge_y + (badge_h - font_brand.size * 1.15) / 2),
                          "监理通", fill=BLUE, font=font_brand)
        else:
            draw.rectangle([card_x + pad, badge_y, card_x + pad + badge_w, badge_y + badge_h], fill=WHITE)
            draw.text((card_x + pad + (badge_w - draw.textlength("监理通", font=font_brand)) / 2,
                       badge_y + (badge_h - font_brand.size * 1.15) / 2),
                      "监理通", fill=BLUE, font=font_brand)
        # logo 下的小字（白字，与徽标左对齐，超宽则与徽标同宽截断）
        cap_y = card_y + band_h + (cap_h - font_cap.size * 1.15) / 2 - font_cap.size * 0.08
        cap = _wm_ellipsize(draw, "广东建设监理", font_cap, badge_w + pad)
        draw.text((card_x + pad, cap_y), cap, fill=WHITE, font=font_cap)
        title_y = card_y + (band_h - font_title.size * 1.2) / 2 - font_title.size * 0.1
    title_x = card_x + pad + badge_w + pad * 0.8
    draw.text(
        (title_x, title_y),
        _wm_ellipsize(draw, title, font_title, card_w - (title_x - card_x) - pad),
        fill=WHITE, font=font_title,
    )

    # ── 白底字段区 ──
    body_top = card_y + header_h
    body_bottom = body_top + row_h * len(rows)
    draw.rectangle([card_x, body_top, card_x + card_w, body_bottom], fill=WHITE)

    label_w = max((draw.textlength(r[0], font=font_row) for r in rows), default=0)
    value_x = card_x + pad + label_w + pad * 0.7
    for i, (label, value, danger) in enumerate(rows):
        y = body_top + i * row_h + (row_h - font_row.size * 1.15) / 2 - font_row.size * 0.08
        color = (200, 40, 40) if danger else BLACK
        draw.text((card_x + pad, y), label, fill=BLACK, font=font_row)
        draw.text((value_x, y), _wm_ellipsize(draw, value, font_row, card_x + card_w - pad - value_x),
                  fill=color, font=font_row)

    # ── 蓝色底部：监理单位（右下角不放任何角标）──
    draw.rectangle([card_x, body_bottom, card_x + card_w, card_y + total_h], fill=BLUE)
    sup = supervision_unit.strip()
    if sup:
        sup_label = _wm_label("监理单位") + "："
        sup_y = body_bottom + (band_h - font_row.size * 1.2) / 2 - font_row.size * 0.08
        draw.text((card_x + pad, sup_y), sup_label, fill=WHITE, font=font_row)
        sup_x = card_x + pad + draw.textlength(sup_label, font=font_row)
        draw.text((sup_x, sup_y),
                  _wm_ellipsize(draw, sup, font_row, card_w - (sup_x - card_x) - pad * 2),
                  fill=WHITE, font=font_row)

    output = io.BytesIO()
    img.save(output, format="JPEG", quality=90)
    return output.getvalue()


async def fetch_weather_auto(lat: float, lon: float) -> str:
    """当前天气：Open-Meteo 优先（无需 key）；配置了和风 key 再兜底一次。

    返回「多云 30℃」样式；取不到返回空串（水印该行整行跳过）。
    """
    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            resp = await client.get(
                _OPEN_METEO_URL,
                params={
                    "latitude": lat,
                    "longitude": lon,
                    "current": "weather_code,temperature_2m",
                    "timezone": "Asia/Shanghai",
                },
            )
            resp.raise_for_status()
            cur = resp.json().get("current") or {}
            from app.services.weather import weather_label
            text = weather_label(cur.get("weather_code"))
            temp = cur.get("temperature_2m")
            parts = [p for p in (
                text,
                f"{round(float(temp))}℃" if temp not in (None, "") else "",
            ) if p]
            if parts:
                return " ".join(parts)
    except Exception as exc:
        logger.info("Open-Meteo 天气获取失败，尝试和风兜底：%s", type(exc).__name__)
    # 和风兜底（配置了 key 才尝试）
    from app.config import settings
    if not settings.weather_api_key:
        return ""
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(
                settings.weather_api_url,
                params={"location": f"{lon},{lat}", "key": settings.weather_api_key},
            )
            resp.raise_for_status()
            now = resp.json().get("now") or {}
            text = now.get("text", "")
            temp = now.get("temp", "")
            return " ".join(p for p in (text, f"{temp}℃" if temp else "") if p)
    except Exception:
        return ""


async def apply_watermark_to_image(
    image_data: bytes,
    project_name: str = "",
    supervisor: str = "",
    unit_project: str = "",
    section: str = "",
    location: str = "",
    work_content: str = "",
    weather: str = "",
    hazard_flag: str = "",
    supervision_unit: str = "",
) -> bytes:
    """为图片添加工程水印卡（版式见 render_watermark_card）。"""
    return render_watermark_card(
        image_bytes=image_data,
        project_name=project_name,
        supervisor=supervisor,
        unit_project=unit_project,
        section=section,
        location=location,
        work_content=work_content,
        weather=weather,
        hazard_flag=hazard_flag,
        supervision_unit=supervision_unit,
    )


# ===== 视频水印 =====


def _escape_drawtext(text: str) -> str:
    """转义 ffmpeg drawtext 滤镜中的特殊字符"""
    if text is None:
        return ""
    # 转义冒号、单引号、反斜杠、逗号
    replacements = {
        "\\": "\\\\\\\\",
        ":": "\\:",
        "'": "\\\\u0027",
        ",": "\\,",
        "%": "\\%",
    }
    out = str(text)
    for k, v in replacements.items():
        out = out.replace(k, v)
    return out


def apply_video_watermark(
    input_path: str | Path,
    output_path: str | Path,
    project_name: str = "",
    supervisor: str = "",
    location: str = "",
    section: str = "",
    weather: str = "",
    captured_at: str = "",
) -> bool:
    """为视频添加水印（右上角 + 左下角）

    使用 ffmpeg drawtext 滤镜叠加水印：
    - 右上角：项目名称 + 拍摄时间 + 拍摄人
    - 左下角：位置 + 施工区域 + 天气

    Args:
        input_path: 原始视频路径
        output_path: 水印视频输出路径
        project_name: 项目名称
        supervisor: 拍摄人
        location: 位置
        section: 施工区域
        weather: 天气
        captured_at: 拍摄时间字符串

    Returns:
        True 表示成功；False 表示失败（已记录日志，不阻断上传）
    """
    input_path = Path(input_path)
    output_path = Path(output_path)

    if not input_path.exists():
        logger.warning(f"视频水印：原始视频不存在 {input_path}")
        return False

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        logger.warning("视频水印：服务器未安装 ffmpeg，跳过水印")
        return False

    now_str = captured_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    font_path = _pick_font_path_for_ffmpeg()

    # 右上角水印行
    top_lines = []
    if project_name:
        top_lines.append(f"工程：{project_name}")
    top_lines.append(f"时间：{now_str}")
    if supervisor:
        top_lines.append(f"拍摄人：{supervisor}")

    # 左下角水印行
    bottom_lines = []
    if location:
        bottom_lines.append(f"位置：{location}")
    if section:
        bottom_lines.append(f"区域：{section}")
    if weather:
        bottom_lines.append(f"天气：{weather}")

    # 构建 drawtext 滤镜链
    filters = []
    # 右上角
    y_pos = 10
    for line in top_lines:
        escaped = _escape_drawtext(line)
        filter_str = (
            f"drawtext=fontfile='{font_path}':text='{escaped}':"
            f"fontcolor=white@0.9:fontsize=22:x=w-tw-15:y={y_pos}:"
            f"box=1:boxcolor=black@0.5:boxborderw=4"
        )
        filters.append(filter_str)
        y_pos += 30
    # 左下角
    y_pos = "h-th-10"
    for idx, line in enumerate(bottom_lines):
        escaped = _escape_drawtext(line)
        if idx == 0:
            filter_str = (
                f"drawtext=fontfile='{font_path}':text='{escaped}':"
                f"fontcolor=white@0.9:fontsize=22:x=15:y={y_pos}:"
                f"box=1:boxcolor=black@0.5:boxborderw=4"
            )
        else:
            # 后续行基于上一行底部偏移（用表达式近似）
            filter_str = (
                f"drawtext=fontfile='{font_path}':text='{escaped}':"
                f"fontcolor=white@0.9:fontsize=22:x=15:"
                f"y=h-th-10-{idx * 30}:"
                f"box=1:boxcolor=black@0.5:boxborderw=4"
            )
        filters.append(filter_str)

    if not filters:
        logger.info("视频水印：无水印内容，跳过")
        return False

    filter_complex = ",".join(filters)

    cmd = [
        ffmpeg,
        "-y",
        "-i", str(input_path),
        "-vf", filter_complex,
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "23",
        "-c:a", "aac",
        "-movflags", "+faststart",
        str(output_path),
    ]

    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=300,
            check=False,
        )
        if proc.returncode != 0:
            logger.warning(
                f"视频水印 ffmpeg 失败（returncode={proc.returncode}）: "
                f"{proc.stderr.decode('utf-8', errors='ignore')[:500]}"
            )
            output_path.unlink(missing_ok=True)  # 清理半成品，防孤儿文件占磁盘
            return False
        if not output_path.exists():
            logger.warning("视频水印：输出文件未生成")
            return False
        logger.info(f"视频水印成功：{output_path}")
        return True
    except subprocess.TimeoutExpired:
        logger.warning("视频水印 ffmpeg 执行超时")
        output_path.unlink(missing_ok=True)
        return False
    except Exception as exc:
        logger.warning(f"视频水印异常：{exc}")
        output_path.unlink(missing_ok=True)
        return False


async def apply_video_watermark_async(
    input_path: str | Path,
    output_path: str | Path,
    project_name: str = "",
    supervisor: str = "",
    location: str = "",
    section: str = "",
    weather: str = "",
    captured_at: str = "",
) -> bool:
    """异步视频水印 - 使用 asyncio 子进程，不阻塞事件循环

    参数与 apply_video_watermark 相同，返回值语义一致。
    """
    input_path = Path(input_path)
    output_path = Path(output_path)

    if not input_path.exists():
        logger.warning(f"视频水印：原始视频不存在 {input_path}")
        return False

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        logger.warning("视频水印：服务器未安装 ffmpeg，跳过水印")
        return False

    now_str = captured_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    font_path = _pick_font_path_for_ffmpeg()

    top_lines = []
    if project_name:
        top_lines.append(f"工程：{project_name}")
    top_lines.append(f"时间：{now_str}")
    if supervisor:
        top_lines.append(f"拍摄人：{supervisor}")

    bottom_lines = []
    if location:
        bottom_lines.append(f"位置：{location}")
    if section:
        bottom_lines.append(f"区域：{section}")
    if weather:
        bottom_lines.append(f"天气：{weather}")

    filters = []
    y_pos = 10
    for line in top_lines:
        escaped = _escape_drawtext(line)
        filter_str = (
            f"drawtext=fontfile='{font_path}':text='{escaped}':"
            f"fontcolor=white@0.9:fontsize=22:x=w-tw-15:y={y_pos}:"
            f"box=1:boxcolor=black@0.5:boxborderw=4"
        )
        filters.append(filter_str)
        y_pos += 30
    y_pos = "h-th-10"
    for idx, line in enumerate(bottom_lines):
        escaped = _escape_drawtext(line)
        if idx == 0:
            filter_str = (
                f"drawtext=fontfile='{font_path}':text='{escaped}':"
                f"fontcolor=white@0.9:fontsize=22:x=15:y={y_pos}:"
                f"box=1:boxcolor=black@0.5:boxborderw=4"
            )
        else:
            filter_str = (
                f"drawtext=fontfile='{font_path}':text='{escaped}':"
                f"fontcolor=white@0.9:fontsize=22:x=15:"
                f"y=h-th-10-{idx * 30}:"
                f"box=1:boxcolor=black@0.5:boxborderw=4"
            )
        filters.append(filter_str)

    if not filters:
        logger.info("视频水印：无水印内容，跳过")
        return False

    filter_complex = ",".join(filters)

    cmd = [
        ffmpeg,
        "-y",
        "-i", str(input_path),
        "-vf", filter_complex,
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "23",
        "-c:a", "aac",
        "-movflags", "+faststart",
        str(output_path),
    ]

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            await asyncio.wait_for(proc.wait(), timeout=300)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            logger.warning("视频水印 ffmpeg 执行超时")
            output_path.unlink(missing_ok=True)  # 清理半成品
            return False

        if proc.returncode != 0:
            stderr = await proc.stderr.read() if proc.stderr else b""
            logger.warning(
                f"视频水印 ffmpeg 失败（returncode={proc.returncode}）: "
                f"{stderr.decode('utf-8', errors='ignore')[:500]}"
            )
            output_path.unlink(missing_ok=True)
            return False
        if not output_path.exists():
            logger.warning("视频水印：输出文件未生成")
            return False
        logger.info(f"视频水印成功：{output_path}")
        return True
    except Exception as exc:
        logger.warning(f"视频水印异常：{exc}")
        output_path.unlink(missing_ok=True)
        return False


async def apply_video_watermark_background(
    user_id: int,
    input_path: str | Path,
    output_path: str | Path,
    project_name: str = "",
    supervisor: str = "",
    location: str = "",
    section: str = "",
    weather: str = "",
    captured_at: str = "",
) -> bool:
    """后台异步视频水印 + WebSocket 进度推送

    在视频上传后立即返回，水印在后台异步执行。
    处理开始、完成、失败时通过 WebSocket 推送进度通知。
    """
    from app.services.ws_hub import broadcast_to_user

    input_path = Path(input_path)
    output_path = Path(output_path)

    # 推送开始事件
    await broadcast_to_user(user_id, {
        "event": "video_watermark_start",
        "data": {
            "filename": input_path.name,
            "message": "视频水印处理开始",
        },
    })

    ok = await apply_video_watermark_async(
        input_path=input_path,
        output_path=output_path,
        project_name=project_name,
        supervisor=supervisor,
        location=location,
        section=section,
        weather=weather,
        captured_at=captured_at,
    )

    # 推送结果事件
    await broadcast_to_user(user_id, {
        "event": "video_watermark_done" if ok else "video_watermark_failed",
        "data": {
            "filename": input_path.name,
            "output": str(output_path) if ok else None,
            "message": "视频水印处理完成" if ok else "视频水印处理失败",
        },
    })

    return ok


def _pick_font_path_for_ffmpeg() -> str:
    """为 ffmpeg drawtext 滤镜挑一个中文字体路径（复用 get_font_path 的唯一真源）。

    ffmpeg 的 ``fontfile`` 参数需要字体文件的**绝对路径**，所以这里用
    ``get_font_path`` 找到字体后取其 ``.path``。找不到中文字体时同样抛
    ``RuntimeError``，而不是把 DejaVu 这种无中文字形的字体塞给 ffmpeg
    （那样视频水印的中文会变成豆腐块，且静默无感知）。
    """
    return get_font_path(48).path
