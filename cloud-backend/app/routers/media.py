"""四端统一媒体上传、取证、业务关联与录音转写。"""
import asyncio
from datetime import datetime
import hashlib
import io
import json
import mimetypes
import re
from pathlib import Path
import shutil
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import get_db
from app.models.hazard import Hazard, HazardStatus
from app.models.image import ImageRecord
from app.models.miniprogram import MediaRecord, MediaType
from app.models.parallel import ParallelInspection
from app.models.rectification import RectificationRecord
from app.models.task_assignment import TaskAssignment
from app.models.user import Project, User
from app.models.work_record import WorkRecord
from app.routers.auth import (
    get_current_user,
    require_project_id,
    project_scope_id,
    can_read_project,
    decode_access_token,
    get_user_from_token,
)
from app.services.ai_client import ai_client
from app.services import model_gateway
from app.services.watermark_service import apply_watermark_to_image
from app.services.watermark_ocr import recognize_watermark
from app.services.media_validation import assert_valid_audio, assert_valid_image

try:
    from PIL import Image as PILImage
except Exception:  # pragma: no cover - image validation remains available without EXIF support
    PILImage = None

router = APIRouter()

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
VIDEO_EXTS = {".mp4", ".mov", ".webm"}
AUDIO_EXTS = {".mp3", ".m4a", ".aac", ".wav", ".webm"}
DOCUMENT_EXTS = {".pdf", ".docx", ".txt", ".md", ".xlsx", ".csv"}
MAX_DOCUMENT_BYTES = 10 * 1024 * 1024  # 文档解析大小限制：10MB
MAX_XLSX_ROWS = 5000
MAX_PDF_PAGES = 50


class MediaResponse(BaseModel):
    id: int
    media_type: str
    url: str
    original_url: str
    file_hash: str
    size_bytes: int
    source: str
    business_type: Optional[str] = None
    business_id: Optional[int] = None
    created_at: str


class DetectMediaRequest(BaseModel):
    save: bool = False
    section: Optional[str] = None
    location: Optional[str] = None
    remark: Optional[str] = None


class LinkMediaRequest(BaseModel):
    media_ids: list[int]
    business_type: str
    business_id: int


def _media_dir(media_type: str) -> Path:
    day = datetime.now().strftime("%Y/%m/%d")
    path = settings.upload_dir / "media" / media_type / day
    path.mkdir(parents=True, exist_ok=True)
    return path


def _public_path(path: Path) -> str:
    relative = path.resolve().relative_to(settings.upload_dir.resolve())
    return f"/uploads/{relative.as_posix()}"


def _safe_ext(filename: str | None, allowed: set[str]) -> str:
    ext = Path(filename or "").suffix.lower()
    if ext not in allowed:
        raise HTTPException(status_code=400, detail=f"不支持的文件类型：{ext or '未知'}")
    return ext


def _extract_exif_capture_time(data: bytes) -> datetime | None:
    """Read the original capture timestamp without treating it as an authoritative business date."""
    if PILImage is None:
        return None
    try:
        with PILImage.open(io.BytesIO(data)) as image:
            exif = image.getexif()
            raw = exif.get(36867) or exif.get(306)  # DateTimeOriginal / DateTime
    except Exception:
        return None
    if not raw:
        return None
    text = str(raw).strip()
    for candidate in (text, text.replace(':', '-', 2)):
        try:
            return datetime.fromisoformat(candidate.replace('Z', '+00:00')).replace(tzinfo=None)
        except ValueError:
            continue
    return None


def _assert_image(data: bytes) -> None:
    assert_valid_image(data)


def _assert_video(data: bytes) -> None:
    is_iso_media = len(data) > 12 and data[4:8] == b"ftyp"
    is_webm = data.startswith(b"\x1a\x45\xdf\xa3")
    if not (is_iso_media or is_webm):
        raise HTTPException(status_code=400, detail="视频文件头无效")


def _assert_audio(data: bytes, ext: str) -> None:
    assert_valid_audio(data, ext)


async def _probe_video_duration(path: Path) -> float:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise HTTPException(status_code=503, detail="服务器未安装 ffprobe，无法安全校验视频时长")
    process = await asyncio.create_subprocess_exec(
        ffprobe,
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(path),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, _ = await process.communicate()
    try:
        duration = float(stdout.decode("utf-8").strip())
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=400, detail="无法读取视频时长") from exc
    if process.returncode != 0 or duration <= 0:
        raise HTTPException(status_code=400, detail="视频文件无法解析")
    return duration


async def _validate_business_link(
    db: AsyncSession,
    project_id: int,
    business_type: str | None,
    business_id: int | None,
) -> None:
    if not business_type and business_id is None:
        return
    if not business_type or business_id is None:
        raise HTTPException(status_code=400, detail="business_type 与 business_id 必须同时提供")
    model_map = {
        "work_record": WorkRecord,
        "hazard": Hazard,
        "task": TaskAssignment,
        "parallel_inspection": ParallelInspection,
    }
    model = model_map.get(business_type)
    if model is None:
        raise HTTPException(status_code=400, detail="不支持的业务关联类型")
    result = await db.execute(
        select(model).where(model.id == business_id, model.project_id == project_id)
    )
    if result.scalar_one_or_none() is None:
        raise HTTPException(status_code=404, detail="关联业务不存在或不属于当前项目")


async def _existing_by_key(
    db: AsyncSession,
    user_id: int,
    idempotency_key: str,
) -> MediaRecord | None:
    result = await db.execute(
        select(MediaRecord).where(
            MediaRecord.uploader_id == user_id,
            MediaRecord.idempotency_key == idempotency_key,
        )
    )
    return result.scalar_one_or_none()


def _serialize(record: MediaRecord) -> dict:
    return MediaResponse(
        id=record.id,
        media_type=record.media_type,
        url=record.processed_path or record.original_path,
        original_url=record.original_path,
        file_hash=record.file_hash,
        size_bytes=record.size_bytes,
        source=record.source,
        business_type=record.business_type,
        business_id=record.business_id,
        created_at=record.created_at.isoformat(),
    ).model_dump()


@router.post("/images")
async def upload_image(
    file: UploadFile = File(...),
    source: str = Form("miniprogram"),
    business_type: Optional[str] = Form(None),
    business_id: Optional[int] = Form(None),
    section: Optional[str] = Form(None),
    location: Optional[str] = Form(None),
    weather: Optional[str] = Form(None),
    unit_project: Optional[str] = Form(None),
    work_content: Optional[str] = Form(None),
    add_system_watermark: bool = Form(False),
    trigger_detection: bool = Form(False),
    idempotency_key_form: Optional[str] = Form(None, alias="idempotency_key"),
    idempotency_key_header: Optional[str] = Header(None, alias="Idempotency-Key"),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    project_id = require_project_id(user)
    key = idempotency_key_header or idempotency_key_form or str(uuid.uuid4())
    existing = await _existing_by_key(db, user.id, key)
    if existing:
        return {**_serialize(existing), "idempotent_replay": True}
    await _validate_business_link(db, project_id, business_type, business_id)
    if business_type == "hazard" and trigger_detection:
        raise HTTPException(
            status_code=400,
            detail="整改/复查影像不能同时触发新隐患识别",
        )

    ext = _safe_ext(file.filename, IMAGE_EXTS)
    data = await file.read()
    if not data or len(data) > settings.max_image_bytes:
        raise HTTPException(status_code=413, detail="图片为空或超过大小限制")
    _assert_image(data)

    project = await db.get(Project, project_id)

    # 先识别照片上已有的水印（第三方水印相机/工程相机等），请求未提供的字段用识别值回填。
    # 识别失败不阻塞上传（recognize_watermark 内部已兜底）。
    watermark_fields: dict = {}
    try:
        watermark_result = await recognize_watermark(data)
    except Exception as exc:  # 双保险：识别异常不阻断上传
        import logging as _logging
        _logging.getLogger(__name__).warning(f"水印识别异常：{exc}")
        watermark_result = {"available": False, "fields": {}}
    if watermark_result.get("available"):
        watermark_fields = watermark_result.get("fields") or {}
        location = location or watermark_fields.get("location") or None
        weather = weather or watermark_fields.get("weather") or None
        section = section or watermark_fields.get("section") or None
    exif_taken_at = _extract_exif_capture_time(data)
    watermark_taken_at = None
    if watermark_fields.get("taken_at"):
        try:
            watermark_taken_at = datetime.fromisoformat(str(watermark_fields["taken_at"]).replace("Z", "+00:00")).replace(tzinfo=None)
        except ValueError:
            pass
    observed_taken_at = watermark_taken_at or exif_taken_at
    taken_at_source = "watermark" if watermark_taken_at else "exif" if exif_taken_at else "unknown"

    directory = _media_dir(MediaType.IMAGE.value)
    file_id = uuid.uuid4().hex
    original = directory / f"{file_id}_original{ext}"
    processed = directory / f"{file_id}_processed{'.jpg' if add_system_watermark else ext}"
    original.write_bytes(data)
    processed_bytes = data
    if add_system_watermark:
        processed_bytes = await apply_watermark_to_image(
            data,
            project_name=project.name if project else "",
            supervisor=user.real_name,
            unit_project=unit_project or "",
            section=section or "",
            location=location or "",
            work_content=work_content or "",
            weather=weather or "",
        )
        # OCR the final camera image too, so the system-generated watermark can
        # provide evidence to the review draft just like an uploaded watermark.
        try:
            watermark_result = await recognize_watermark(processed_bytes)
            watermark_fields = watermark_result.get("fields") or {}
            if watermark_result.get("available"):
                location = location or watermark_fields.get("location") or None
                weather = weather or watermark_fields.get("weather") or None
                section = section or watermark_fields.get("section") or watermark_fields.get("work_area") or None
            if watermark_fields.get("taken_at"):
                try:
                    watermark_taken_at = datetime.fromisoformat(str(watermark_fields["taken_at"]).replace("Z", "+00:00")).replace(tzinfo=None)
                except ValueError:
                    pass
            observed_taken_at = watermark_taken_at or exif_taken_at
            taken_at_source = "watermark" if watermark_taken_at else "exif" if exif_taken_at else "unknown"
        except Exception as exc:
            import logging as _logging
            _logging.getLogger(__name__).warning("系统水印 OCR 失败：%s", type(exc).__name__)
    processed.write_bytes(processed_bytes)
    digest = hashlib.sha256(processed_bytes).hexdigest()

    record = MediaRecord(
        project_id=project_id,
        uploader_id=user.id,
        media_type=MediaType.IMAGE.value,
        source=source,
        original_path=_public_path(original),
        processed_path=_public_path(processed),
        mime_type="image/jpeg" if add_system_watermark else (file.content_type or mimetypes.guess_type(file.filename or "")[0] or "image/jpeg"),
        size_bytes=len(processed_bytes),
        file_hash=digest,
        idempotency_key=key,
        business_type=business_type,
        business_id=business_id,
        section=section,
        location=location,
        weather=weather,
        metadata_json={
            **({"watermark": watermark_fields} if watermark_fields else {}),
            "watermark_ocr": watermark_result,
            "system_watermark_added": add_system_watermark,
            "capture_time": observed_taken_at.isoformat() if observed_taken_at else None,
            "capture_time_source": taken_at_source,
        },
    )
    db.add(record)
    await db.flush()

    hazard_payload = None
    hazard_id = business_id if business_type == "hazard" else None
    if trigger_detection:
        try:
            detection = await ai_client.detect_hazard(data, file.filename or "capture.jpg")
        except Exception as exc:
            await db.rollback()
            original.unlink(missing_ok=True)
            processed.unlink(missing_ok=True)
            raise HTTPException(status_code=502, detail=f"AI识别服务异常：{exc}") from exc
        hazard_payload = detection
        has_hazard = bool(detection.get("has_hazard")) or (
            detection.get("risk_status") == "存在隐患"
        )
        if has_hazard:
            hazard = Hazard(
                project_id=project_id,
                reporter_id=user.id,
                status=HazardStatus.REPORTED.value,
                risk_status=detection.get("risk_status"),
                risk_category=detection.get("risk_category"),
                top1_risk=detection.get("top1_risk"),
                evidence=detection.get("evidence", []),
                uncertainty=detection.get("uncertainty"),
                recheck_suggestion=detection.get("recheck_suggestion", []),
                scene_related=detection.get("scene_related"),
                image_path=record.processed_path,
                section=section,
                location=location,
            )
            db.add(hazard)
            await db.flush()
            hazard_id = hazard.id
        record.metadata_json = {
            **(record.metadata_json or {}),
            "detection": detection,
            "hazard_id": hazard_id,
        }

    if business_type == "hazard" and business_id is not None:
        hazard = await db.get(Hazard, business_id)
        if hazard is None or hazard.project_id != project_id:
            raise HTTPException(status_code=404, detail="关联隐患不存在")
        hazard.rectification_image_path = record.processed_path
        hazard.status = HazardStatus.RECHECK_PENDING.value
        rect_result = await db.execute(
            select(RectificationRecord).where(
                RectificationRecord.hazard_id == business_id
            )
        )
        rectification = rect_result.scalars().first()
        if rectification is None:
            rectification = RectificationRecord(hazard_id=business_id)
            db.add(rectification)
        rectification.rectification_image_path = record.processed_path
        rectification.rectified_at = datetime.now()

    if business_type == "work_record" and business_id is not None:
        # 与 /media/link 保持一致：直传挂到工作记录时同步取证照片字段，
        # 否则详情页（inspection_photos/witness_photos）与生成文书的 attached_images 都看不到本次照片。
        work_record = await db.get(WorkRecord, business_id)
        if work_record is None or work_record.project_id != project_id:
            raise HTTPException(status_code=404, detail="关联工作记录不存在")
        photo_url = record.processed_path or record.original_path
        if work_record.record_type == "见证":
            work_record.witness_photos = list(
                dict.fromkeys((work_record.witness_photos or []) + [photo_url])
            )
        else:
            work_record.inspection_photos = list(
                dict.fromkeys((work_record.inspection_photos or []) + [photo_url])
            )
        metadata = dict(work_record.content_json or {})
        metadata["media_ids"] = list(
            dict.fromkeys((metadata.get("media_ids") or []) + [record.id])
        )
        work_record.content_json = metadata

    db.add(ImageRecord(
        project_id=project_id,
        uploader_id=user.id,
        source=source,
        original_path=record.original_path,
        watermarked_path=record.processed_path,
        taken_at=observed_taken_at or datetime.now(),
        location=location,
        section=section,
        weather=weather,
        hazard_id=hazard_id,
        file_hash=digest,
        remark=(
            "整改/复查影像"
            if business_type == "hazard"
            else "微信小程序/统一媒体上传"
        ),
    ))
    try:
        await db.commit()
    except Exception:
        # commit 失败：回滚并清理两张已落盘文件，防孤儿图残留
        await db.rollback()
        original.unlink(missing_ok=True)
        processed.unlink(missing_ok=True)
        raise
    await db.refresh(record)
    return {
        **_serialize(record),
        "idempotent_replay": False,
        "hazard_id": hazard_id,
        "detection": hazard_payload,
        "watermark": watermark_result,
        "capture_time": observed_taken_at.isoformat() if observed_taken_at else None,
        "capture_time_source": taken_at_source,
    }


@router.post("/videos")
async def upload_video(
    file: UploadFile = File(...),
    source: str = Form("miniprogram"),
    business_type: Optional[str] = Form(None),
    business_id: Optional[int] = Form(None),
    duration_seconds: Optional[int] = Form(None),
    section: Optional[str] = Form(None),
    location: Optional[str] = Form(None),
    weather: Optional[str] = Form(None),
    idempotency_key_form: Optional[str] = Form(None, alias="idempotency_key"),
    idempotency_key_header: Optional[str] = Header(None, alias="Idempotency-Key"),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    project_id = require_project_id(user)
    key = idempotency_key_header or idempotency_key_form or str(uuid.uuid4())
    existing = await _existing_by_key(db, user.id, key)
    if existing:
        return {**_serialize(existing), "idempotent_replay": True}
    await _validate_business_link(db, project_id, business_type, business_id)

    ext = _safe_ext(file.filename, VIDEO_EXTS)
    data = await file.read()
    if not data or len(data) > settings.max_video_bytes:
        raise HTTPException(status_code=413, detail="视频为空或超过大小限制")
    _assert_video(data)
    path = _media_dir(MediaType.VIDEO.value) / f"{uuid.uuid4().hex}{ext}"
    path.write_bytes(data)
    try:
        probed_duration = await _probe_video_duration(path)
        if probed_duration > settings.max_video_duration_seconds:
            raise HTTPException(
                status_code=413,
                detail=f"视频时长超过 {settings.max_video_duration_seconds} 秒限制",
            )
    except Exception:
        path.unlink(missing_ok=True)
        raise
    record = MediaRecord(
        project_id=project_id,
        uploader_id=user.id,
        media_type=MediaType.VIDEO.value,
        source=source,
        original_path=_public_path(path),
        mime_type=file.content_type or "video/mp4",
        size_bytes=len(data),
        duration_seconds=round(probed_duration),
        file_hash=hashlib.sha256(data).hexdigest(),
        idempotency_key=key,
        business_type=business_type,
        business_id=business_id,
        section=section,
        location=location,
    )
    db.add(record)
    await db.flush()

    # 自动调用视频水印服务（异步，不阻塞上传响应）
    watermarked_url: Optional[str] = None
    watermarked_fs_path: Optional[Path] = None
    try:
        from app.services.watermark_service import apply_video_watermark_async
        project = await db.get(Project, project_id)
        watermarked_fs_path = _media_dir(MediaType.VIDEO.value) / f"{path.stem}_watermarked.mp4"
        ok = await apply_video_watermark_async(
            input_path=path,
            output_path=watermarked_fs_path,
            project_name=project.name if project else "",
            supervisor=user.real_name,
            location=location or "",
            section=section or "",
            weather=weather or "",
        )
        if ok and watermarked_fs_path.exists():
            watermarked_url = _public_path(watermarked_fs_path)
            record.processed_path = watermarked_url
            await db.flush()
    except Exception as exc:
        import logging as _logging
        _logging.getLogger(__name__).warning(f"视频水印失败：{exc}")

    # 创建视频记录（VideoRecord），便于业务查询
    try:
        from app.models.video import VideoRecord
        video_record = VideoRecord(
            project_id=project_id,
            user_id=user.id,
            original_path=_public_path(path),
            watermarked_path=watermarked_url,
            duration=probed_duration,
            location=location,
            weather=weather,
            captured_at=datetime.now(),
            source=source,
            file_hash=hashlib.sha256(data).hexdigest(),
            business_type=business_type,
            business_id=business_id,
        )
        db.add(video_record)
    except Exception as exc:
        # 🔴 2026-10-27：原来是 `except Exception: pass` —— 完全静默。
        # 这段在**主上传路径**上（视频本体已 add/flush，VideoRecord 是冗余索引行），
        # 吞掉异常会让「建档静默失败」无从追查，与上方水印失败记 warning 的口径也不一致。
        # 冗余行失败不该让整次上传 500，所以仍不重抛，但必须留痕。
        import logging as _logging
        _logging.getLogger(__name__).warning(
            "视频冗余索引 VideoRecord 建档失败（视频本体已入库，不影响上传结果）：%s", exc
        )

    try:
        await db.commit()
    except Exception:
        # commit 失败：回滚并清理已落盘的原始+水印视频，防孤儿文件（最大 200MB/次）
        await db.rollback()
        path.unlink(missing_ok=True)
        if watermarked_fs_path is not None:
            watermarked_fs_path.unlink(missing_ok=True)
        raise
    await db.refresh(record)
    return {**_serialize(record), "idempotent_replay": False}


@router.post("/audio/transcribe")
async def upload_audio_and_transcribe(
    file: UploadFile = File(...),
    language: str = Form("zh"),
    source: str = Form("miniprogram"),
    idempotency_key_form: Optional[str] = Form(None, alias="idempotency_key"),
    idempotency_key_header: Optional[str] = Header(None, alias="Idempotency-Key"),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    project_id = require_project_id(user)
    key = idempotency_key_header or idempotency_key_form or str(uuid.uuid4())
    existing = await _existing_by_key(db, user.id, key)
    if existing and existing.metadata_json and existing.metadata_json.get("transcription"):
        return {
            **_serialize(existing),
            **existing.metadata_json["transcription"],
            "idempotent_replay": True,
        }

    ext = _safe_ext(file.filename, AUDIO_EXTS)
    data = await file.read()
    if not data or len(data) > settings.max_audio_bytes:
        raise HTTPException(status_code=413, detail="录音为空或超过大小限制")
    _assert_audio(data, ext)
    path = _media_dir(MediaType.AUDIO.value) / f"{uuid.uuid4().hex}{ext}"
    path.write_bytes(data)
    try:
        transcription = await model_gateway.transcribe_audio(
            data,
            filename=file.filename or path.name,
            content_type=file.content_type or "application/octet-stream",
            language=language,
        )
    except Exception as exc:
        path.unlink(missing_ok=True)
        raise HTTPException(status_code=503, detail=f"语音识别不可用：{exc}") from exc

    record = MediaRecord(
        project_id=project_id,
        uploader_id=user.id,
        media_type=MediaType.AUDIO.value,
        source=source,
        original_path=_public_path(path),
        mime_type=file.content_type or "audio/mpeg",
        size_bytes=len(data),
        duration_seconds=int(transcription.get("duration", 0)),
        file_hash=hashlib.sha256(data).hexdigest(),
        idempotency_key=key,
        metadata_json={"transcription": transcription},
    )
    db.add(record)
    await db.commit()
    await db.refresh(record)
    return {
        **_serialize(record),
        **transcription,
        "idempotent_replay": False,
    }


def _extract_pdf_text(data: bytes) -> str:
    """按页提取 PDF 纯文本并拼接。pypdf 失败或提取过少时回退 PyMuPDF
    （对 CJK 编码、复杂字体的文本型 PDF 兼容性更好）。"""
    text = ""
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
    except Exception:
        text = ""
    if len(text.strip()) >= 20:
        return text
    try:
        import fitz  # PyMuPDF

        with fitz.open(stream=data, filetype="pdf") as doc:
            alt = "\n".join(page.get_text() for page in doc)
            if len(alt.strip()) > len(text.strip()):
                return alt
    except ImportError:
        pass
    except Exception:
        pass
    return text


def _extract_docx_text(data: bytes) -> str:
    """提取 docx 段落与表格文本。"""
    from docx import Document

    doc = Document(io.BytesIO(data))
    lines = [p.text for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells]
            if any(cells):
                lines.append("\t".join(cells))
    return "\n".join(lines)


def _extract_plain_text(data: bytes) -> str:
    """解码 txt/md/csv 文本，utf-8 失败则回退 gbk。"""
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("gbk", errors="replace")


def _cell_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M" if value.hour or value.minute else "%Y-%m-%d")
    return str(value).strip()


def _detect_header_row(rows: list[list[str]]) -> int:
    """在前 10 行里找最像表头的一行：命中关键词最多且非空列 ≥2。"""
    keys = ("日期", "时间", "部位", "位置", "区域", "类型", "内容", "事项", "问题",
            "处理", "人员", "记录", "工程", "施工", "巡视", "旁站", "验收", "见证")
    best, best_score = -1, 0
    for idx, row in enumerate(rows[:10]):
        cells = [cell for cell in row if cell]
        if len(cells) < 2:
            continue
        # 合并单元格的大标题（A1:G1 = 项目名）不能当表头：整行值相同且无字段名。
        if len(set(cells)) < 2:
            continue
        # 表头应是若干短标签；长标题行（如“沙盛四路等4条道路工程”）一律跳过。
        if max(len(cell) for cell in cells) > 24:
            continue
        score = sum(1 for cell in cells if any(key in cell for key in keys))
        if score > best_score:
            best, best_score = idx, score
    return best


def _extract_xlsx_blocks(data: bytes) -> dict:
    """xlsx → 结构化行块；合并单元格回填，保留 sheet/行号。"""
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(data), data_only=True)
    blocks: list[dict] = []
    tables: list[dict] = []
    text_lines: list[str] = []
    truncated = False
    for ws in wb.worksheets:
        rows: list[list[str]] = []
        for row in ws.iter_rows(values_only=True):
            rows.append([_cell_text(cell) for cell in row])
            if len(rows) > MAX_XLSX_ROWS:
                truncated = True
                break
        if not any(any(cell for cell in row) for row in rows):
            continue
        # 合并单元格：把左上角的值回填到整个区域，避免“日期只写第一行”丢归属
        for merged in ws.merged_cells.ranges:
            top = _cell_text(ws.cell(merged.min_row, merged.min_col).value)
            if not top:
                continue
            for r in range(merged.min_row, min(merged.max_row, len(rows)) + 1):
                for c in range(merged.min_col, merged.max_col + 1):
                    if r - 1 < len(rows) and c - 1 < len(rows[r - 1]) and not rows[r - 1][c - 1]:
                        rows[r - 1][c - 1] = top
        header_row = _detect_header_row(rows)
        if header_row >= 0:
            headers = [cell or f"列{i + 1}" for i, cell in enumerate(rows[header_row])]
        else:
            width0 = max((len(row) for row in rows[:10]), default=0)
            headers = [f"列{i + 1}" for i in range(width0)]
        width = len(headers)
        tables.append({
            "sheet": ws.title, "header_row": (header_row + 1) if header_row >= 0 else 0,
            "headers": headers[:width],
            "row_count": max(0, len(rows) - (header_row + 1)),
        })
        text_lines.append(f"【工作表：{ws.title}】")
        for idx in range(max(header_row, 0), len(rows)):
            cells = rows[idx]
            if not any(cells):
                continue
            mapped = {
                headers[i]: cells[i]
                for i in range(min(width, len(cells)))
                if i < width and cells[i]
            }
            line = " | ".join(f"{key}：{value}" for key, value in mapped.items())
            if not line:
                continue
            text_lines.append(line)
            # 表头行本身不作为记录块
            if idx == header_row:
                continue
            blocks.append({
                "id": f"xlsx:{ws.title}:{idx + 1}",
                "kind": "row", "sheet": ws.title, "row": idx + 1,
                "cells": mapped, "text": line,
            })
    return {
        "blocks": blocks, "tables": tables,
        "text": "\n".join(text_lines),
        "meta": {
            "sheets": len(wb.worksheets), "block_count": len(blocks),
            "truncated": truncated,
        },
    }


def _extract_pdf_blocks(data: bytes) -> dict:
    """PDF → 逐页文本块；优先 pypdf，提取过少时回退 PyMuPDF。"""
    pages: list[str] = []
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        pages = [(page.extract_text() or "") for page in reader.pages[:MAX_PDF_PAGES]]
    except Exception:
        pages = []
    if sum(len(text.strip()) for text in pages) < 20:
        try:
            import fitz  # PyMuPDF

            with fitz.open(stream=data, filetype="pdf") as doc:
                pages = [page.get_text() for page in doc][:MAX_PDF_PAGES]
        except ImportError:
            pass
        except Exception:
            pass
    blocks = [
        {"id": f"pdf:{idx + 1}", "kind": "page", "page": idx + 1, "text": text.strip()}
        for idx, text in enumerate(pages) if text.strip()
    ]
    return {
        "blocks": blocks, "tables": [],
        "text": "\n\n".join(block["text"] for block in blocks),
        "meta": {
            "pages": len(pages), "block_count": len(blocks),
            "truncated": len(pages) >= MAX_PDF_PAGES,
            "scanned": not blocks,
        },
    }


@router.post("/document/parse")
async def parse_document(
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
):
    """上传文档并提取纯文本，供微信小程序智能体页导入聊天/本地文件。"""
    ext = _safe_ext(file.filename, DOCUMENT_EXTS)
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="文档文件为空")
    if len(data) > MAX_DOCUMENT_BYTES:
        raise HTTPException(status_code=400, detail="文档超过 10MB 大小限制")
    blocks: list[dict] = []
    tables: list[dict] = []
    meta: dict = {}
    try:
        if ext == ".pdf":
            parsed = _extract_pdf_blocks(data)
            text, blocks, tables, meta = (
                parsed["text"], parsed["blocks"], parsed["tables"], parsed["meta"],
            )
        elif ext == ".xlsx":
            parsed = _extract_xlsx_blocks(data)
            text, blocks, tables, meta = (
                parsed["text"], parsed["blocks"], parsed["tables"], parsed["meta"],
            )
        elif ext == ".docx":
            text = _extract_docx_text(data)
            blocks = [{"id": "docx:1", "kind": "text", "text": text}]
        elif ext == ".csv":
            text = _extract_plain_text(data)
            blocks = [{"id": "csv:1", "kind": "text", "text": text}]
        else:
            text = _extract_plain_text(data)
            blocks = [{"id": "text:1", "kind": "text", "text": text}]
    except Exception as exc:
        import logging as _logging
        _logging.getLogger(__name__).warning(f"文档解析失败：{file.filename}：{exc}")
        raise HTTPException(status_code=400, detail=f"文档解析失败：{exc}") from exc
    if not text.strip():
        import logging as _logging
        _logging.getLogger(__name__).warning(
            "文档解析无文本：%s（%d B, ext=%s）——多为扫描件/图片型 PDF",
            file.filename, len(data), ext,
        )
        raise HTTPException(
            status_code=400,
            detail="未能从文档提取到文字：该文件可能是扫描件或图片型 PDF，请把页面拍照后用图片发送识别",
        )
    import logging as _logging
    _logging.getLogger(__name__).info(
        "文档解析成功：%s（%d 字符）", file.filename, len(text.strip())
    )
    return {
        "filename": file.filename,
        "file_hash": hashlib.sha256(data).hexdigest(),
        "text": text,
        "blocks": blocks,
        "tables": tables,
        "meta": {"ext": ext, "characters": len(text.strip()), **meta},
    }


@router.post("/attachment/upload")
async def upload_agent_attachment(
    file: UploadFile = File(...),
    conversation_id: str = Form(""),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """保存会话附件原始字节，返回句柄；内容由 agent 用工具按需读取。"""
    from app.services import agent_attachment_service as attachments

    data = await file.read(attachments.MAX_BYTES + 1)
    if not data:
        raise HTTPException(status_code=400, detail="附件为空")
    if len(data) > attachments.MAX_BYTES:
        raise HTTPException(status_code=413, detail="附件超过 25MB")
    try:
        row = await attachments.store_attachment(
            db,
            user_id=int(user.id),
            project_id=project_scope_id(user),
            conversation_id=(conversation_id or "").strip()[:64],
            filename=file.filename or "attachment",
            data=data,
        )
        await db.commit()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "id": row.id,
        "filename": row.filename,
        "size": row.size,
        "sha256": row.sha256,
        "handle": attachments.handle_text(row),
        **({"url": f"/media/attachment/{row.id}/image"} if row.ext in IMAGE_EXTS else {}),
    }


@router.get("/attachment/{attachment_id}/image")
async def get_agent_attachment_image(
    attachment_id: int,
    access_token: str = Query(""),
    authorization: Optional[str] = Header(None),
    db: AsyncSession = Depends(get_db),
):
    """按附件 id 回显图片（仅图片，且校验账号/项目）。

    <image> 不能带 Authorization 头，因此同时接受 ?access_token=。
    """
    from app.models.agent_attachment import AgentAttachment

    raw = (access_token or "").strip()
    if not raw and authorization and authorization.lower().startswith("bearer "):
        raw = authorization[7:].strip()
    if not raw:
        raise HTTPException(status_code=401, detail="未登录")
    decode_access_token(raw)
    user = await get_user_from_token(raw, db)
    row = await db.get(AgentAttachment, int(attachment_id))
    if not row or int(row.user_id) != int(user.id):
        raise HTTPException(status_code=404, detail="附件不存在")
    if row.project_id != project_scope_id(user):
        raise HTTPException(status_code=404, detail="附件不存在")
    if row.ext not in IMAGE_EXTS:
        raise HTTPException(status_code=404, detail="附件不是图片")
    path = Path(row.storage_path)
    if not path.exists():
        raise HTTPException(status_code=404, detail="附件文件不存在")
    return FileResponse(path, media_type=mimetypes.guess_type(row.filename or "")[0] or "image/jpeg",
                        filename=row.filename)


@router.post("/watermark/recognize")
async def recognize_image_watermark(
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
):
    """识别图片上的水印信息（不落库），供工作台“先识别一下”预览。

    返回 {"available", "fields", "lines"}：fields 含
    taken_at / location / weather / person / project / section / lat / lon（能识别到的才有）。
    """
    _safe_ext(file.filename, IMAGE_EXTS)
    data = await file.read()
    if not data or len(data) > settings.max_image_bytes:
        raise HTTPException(status_code=413, detail="图片为空或超过大小限制")
    _assert_image(data)
    return await recognize_watermark(data)


@router.post("/images/observe")
async def observe_uploaded_image(
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
):
    """Neutral visual observation for work-record evidence, separate from hazard detection."""
    del user
    _safe_ext(file.filename, IMAGE_EXTS)
    data = await file.read(settings.max_image_bytes + 1)
    if not data or len(data) > settings.max_image_bytes:
        raise HTTPException(status_code=413, detail="图片为空或超过大小限制")
    _assert_image(data)
    try:
        observation = await model_gateway.observe_image(
            data,
            content_type=file.content_type or mimetypes.guess_type(file.filename or "")[0] or "image/jpeg",
        )
    except Exception as exc:
        raise HTTPException(status_code=503, detail="通用图片理解暂不可用，请稍后重试") from exc
    return {"available": True, "observation": observation}


@router.get("")
async def list_media(
    media_type: Optional[str] = None,
    business_type: Optional[str] = None,
    business_id: Optional[int] = None,
    limit: int = 50,
    all_projects: bool = Query(False, description="公司级账号：跨项目汇总（仅读）"),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    scope = project_scope_id(user, all_projects)
    query = select(MediaRecord)
    if scope is not None:
        query = query.where(MediaRecord.project_id == scope)
    if media_type:
        query = query.where(MediaRecord.media_type == media_type)
    if business_type:
        query = query.where(MediaRecord.business_type == business_type)
    if business_id is not None:
        query = query.where(MediaRecord.business_id == business_id)
    result = await db.execute(
        query.order_by(MediaRecord.created_at.desc()).limit(min(max(limit, 1), 100))
    )
    items = result.scalars().all()
    return {"items": [_serialize(item) for item in items], "total": len(items)}


@router.post("/link")
async def link_media(
    req: LinkMediaRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """将“先上传、后创建业务”的媒体批量关联到业务记录。

    眼镜端在工作记录保存前就可能已经完成拍照上传，因此不能在上传请求里
    携带尚不存在的 business_id。本接口在业务记录创建成功后完成关联，并
    同步维护工作记录的取证图片字段。
    """
    project_id = require_project_id(user)
    media_ids = list(dict.fromkeys(req.media_ids))
    if not media_ids:
        raise HTTPException(status_code=400, detail="media_ids 不能为空")
    if len(media_ids) > 50:
        raise HTTPException(status_code=400, detail="单次最多关联 50 个媒体")
    await _validate_business_link(
        db,
        project_id,
        req.business_type,
        req.business_id,
    )
    result = await db.execute(
        select(MediaRecord).where(
            MediaRecord.id.in_(media_ids),
            MediaRecord.project_id == project_id,
            MediaRecord.uploader_id == user.id,
        )
    )
    records = result.scalars().all()
    found_ids = {record.id for record in records}
    missing_ids = [item for item in media_ids if item not in found_ids]
    if missing_ids:
        raise HTTPException(
            status_code=404,
            detail=f"媒体不存在或无权关联：{missing_ids}",
        )
    for record in records:
        if record.business_id is not None and (
            record.business_type != req.business_type
            or record.business_id != req.business_id
        ):
            raise HTTPException(
                status_code=409,
                detail=f"媒体 {record.id} 已关联其他业务",
            )
        record.business_type = req.business_type
        record.business_id = req.business_id

    if req.business_type == "work_record":
        work_record = await db.get(WorkRecord, req.business_id)
        if work_record is None or work_record.project_id != project_id:
            raise HTTPException(status_code=404, detail="工作记录不存在")
        image_urls = [
            record.processed_path or record.original_path
            for record in records
            if record.media_type == MediaType.IMAGE.value
        ]
        if work_record.record_type == "见证":
            work_record.witness_photos = list(
                dict.fromkeys((work_record.witness_photos or []) + image_urls)
            )
        else:
            work_record.inspection_photos = list(
                dict.fromkeys((work_record.inspection_photos or []) + image_urls)
            )
        metadata = dict(work_record.content_json or {})
        metadata["media_ids"] = list(
            dict.fromkeys((metadata.get("media_ids") or []) + media_ids)
        )
        work_record.content_json = metadata

    await db.commit()
    return {
        "detail": f"已关联 {len(records)} 个媒体",
        "media_ids": media_ids,
        "business_type": req.business_type,
        "business_id": req.business_id,
    }


def _stored_media_path(record: MediaRecord) -> Path:
    """将媒体公开 URL 安全解析为 uploads 目录下的本地路径。"""
    public_path = record.original_path or record.processed_path
    if not public_path:
        raise HTTPException(status_code=404, detail="媒体文件路径为空")
    relative = public_path.removeprefix("/uploads/").lstrip("/")
    path = (settings.upload_dir / relative).resolve()
    upload_root = settings.upload_dir.resolve()
    if not path.is_relative_to(upload_root) or not path.is_file():
        raise HTTPException(status_code=404, detail="媒体文件不存在")
    return path


async def _media_detection(
    db: AsyncSession,
    record: MediaRecord,
) -> tuple[dict, int | None]:
    """返回媒体识别结果；优先复用上传时已完成的识别。"""
    metadata = record.metadata_json or {}
    cached = metadata.get("detection")
    hazard_id = metadata.get("hazard_id")
    if isinstance(cached, dict):
        return cached, int(hazard_id) if hazard_id else None

    path = _stored_media_path(record)
    try:
        detection = await ai_client.detect_hazard(path.read_bytes(), path.name)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"AI识别服务异常：{exc}") from exc
    record.metadata_json = {**metadata, "detection": detection}
    await db.commit()
    return detection, None


def _serialize_hazard(hazard: Hazard) -> dict:
    return {
        "id": hazard.id,
        "status": hazard.status,
        "risk_status": hazard.risk_status,
        "risk_category": hazard.risk_category,
        "top1_risk": hazard.top1_risk,
        "evidence": hazard.evidence or [],
        "section": hazard.section,
        "location": hazard.location,
        "image_path": hazard.image_path,
        "created_at": hazard.created_at.isoformat() if hazard.created_at else None,
    }


@router.post("/{media_id}/detect")
async def detect_media(
    media_id: int,
    req: DetectMediaRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """使用已上传媒体执行识别，供眼镜端弱网分步上传流程调用。"""
    project_id = require_project_id(user)
    result = await db.execute(
        select(MediaRecord).where(
            MediaRecord.id == media_id,
            MediaRecord.project_id == project_id,
        )
    )
    record = result.scalar_one_or_none()
    if not record or record.media_type != MediaType.IMAGE.value:
        raise HTTPException(status_code=404, detail="图片媒体不存在")
    detection, _ = await _media_detection(db, record)
    return detection


@router.post("/{media_id}/detect-and-save")
async def detect_media_and_save(
    media_id: int,
    req: DetectMediaRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """识别已上传图片并确保形成一条隐患记录。"""
    project_id = require_project_id(user)
    result = await db.execute(
        select(MediaRecord).where(
            MediaRecord.id == media_id,
            MediaRecord.project_id == project_id,
        )
    )
    record = result.scalar_one_or_none()
    if not record or record.media_type != MediaType.IMAGE.value:
        raise HTTPException(status_code=404, detail="图片媒体不存在")

    detection, hazard_id = await _media_detection(db, record)
    if hazard_id:
        existing = await db.get(Hazard, hazard_id)
        if existing and existing.project_id == project_id:
            return _serialize_hazard(existing)

    has_hazard = bool(detection.get("has_hazard")) or (
        detection.get("risk_status") == "存在隐患"
    )
    if not has_hazard:
        raise HTTPException(status_code=409, detail="识别结果未发现隐患，无需保存")

    hazard = Hazard(
        project_id=project_id,
        reporter_id=user.id,
        status=HazardStatus.REPORTED.value,
        risk_status=detection.get("risk_status"),
        risk_category=detection.get("risk_category"),
        top1_risk=detection.get("top1_risk"),
        evidence=detection.get("evidence", []),
        uncertainty=detection.get("uncertainty"),
        recheck_suggestion=detection.get("recheck_suggestion", []),
        scene_related=detection.get("scene_related"),
        image_path=record.processed_path or record.original_path,
        section=req.section or record.section,
        location=req.location or record.location,
        remark=req.remark,
    )
    db.add(hazard)
    await db.flush()
    record.metadata_json = {
        **(record.metadata_json or {}),
        "detection": detection,
        "hazard_id": hazard.id,
    }
    await db.commit()
    await db.refresh(hazard)
    return _serialize_hazard(hazard)


@router.get("/{media_id}")
async def get_media(
    media_id: int,
    all_projects: bool = Query(False, description="公司级账号：可查看其他项目（仅读）"),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    scope = project_scope_id(user, all_projects)
    stmt = select(MediaRecord).where(MediaRecord.id == media_id)
    if scope is not None:
        stmt = stmt.where(MediaRecord.project_id == scope)
    result = await db.execute(stmt)
    record = result.scalar_one_or_none()
    if not record:
        raise HTTPException(status_code=404, detail="媒体不存在")
    return {
        **_serialize(record),
        "duration_seconds": record.duration_seconds,
        "section": record.section,
        "location": record.location,
        "weather": record.weather,
        "metadata": record.metadata_json,
    }


# ---- 视频分段上传 / 合并 / 下载（小程序长视频） ----
VIDEO_SEGMENT_ROOT = settings.upload_dir / "video_segments"


def _segment_dir(user: User, recording_id: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", recording_id or ""):
        raise HTTPException(status_code=400, detail="录音编号无效")
    project_id = project_scope_id(user)
    if not project_id:
        raise HTTPException(status_code=400, detail="当前账号未绑定项目")
    return VIDEO_SEGMENT_ROOT / str(project_id) / recording_id


@router.post("/videos/segments/{recording_id}/{index:int}")
async def upload_video_segment(
    recording_id: str,
    index: int,
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
):
    data = await file.read(settings.max_video_bytes + 1)
    if not data:
        raise HTTPException(status_code=400, detail="分段视频为空")
    if len(data) > settings.max_video_bytes:
        raise HTTPException(status_code=413, detail="分段视频超过大小限制")
    _assert_video(data)
    directory = _segment_dir(user, recording_id)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{int(index):03d}.mp4"
    path.write_bytes(data)
    return {"ok": True, "index": int(index), "size": len(data)}


@router.post("/videos/segments/{recording_id}/merge")
async def merge_video_segments(
    recording_id: str,
    user: User = Depends(get_current_user),
):
    directory = _segment_dir(user, recording_id)
    segments = sorted(
        (p for p in directory.glob("*.mp4") if p.stem.isdigit()),
        key=lambda p: int(p.stem),
    ) if directory.exists() else []
    if not segments:
        raise HTTPException(status_code=404, detail="没有可合并的分段视频")
    list_path = directory / "concat.txt"
    list_path.write_text(
        "\n".join(f"file '{path.resolve().as_posix()}'" for path in segments) + "\n",
        encoding="utf-8",
    )
    output = directory / "merged.mp4"

    async def _run(extra: list[str]) -> tuple[int, bytes]:
        if output.exists():
            output.unlink()
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(list_path),
            *extra, str(output),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await proc.communicate()
        return proc.returncode or 0, stderr

    code, err = await _run(["-c", "copy"])
    if code != 0:
        code, err = await _run(["-c:v", "libx264", "-c:a", "aac", "-movflags", "+faststart"])
    if code != 0 or not output.exists():
        raise HTTPException(status_code=500, detail=f"视频合并失败：{err.decode('utf-8', 'ignore')[-300:]}")
    project_id = project_scope_id(user)
    return {
        "ok": True,
        "url": f"/uploads/video_segments/{project_id}/{recording_id}/merged.mp4",
        "size": output.stat().st_size,
        "segments": len(segments),
    }


@router.get("/videos/segments/{recording_id}/download")
async def download_merged_video(
    recording_id: str,
    user: User = Depends(get_current_user),
):
    directory = _segment_dir(user, recording_id)
    path = directory / "merged.mp4"
    if not path.exists():
        raise HTTPException(status_code=404, detail="合并视频不存在，请先合并")
    return FileResponse(path, media_type="video/mp4", filename=f"{recording_id}.mp4")
