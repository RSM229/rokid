"""work_record 入参归一化（纯逻辑，从 agent_tools 拆出）。

只处理内容/水印/占位词/部位与工序，不做类型推断、表单合同、DB。
"""
from __future__ import annotations

from typing import Any

from app.services import agent_request_plan, multi_image_split
from app.services.agent_tools_read import _norm_record_type


_PLACEHOLDER_WORDS = (
    "日常", "常规", "例行", "今天", "今日", "现在", "一次", "现场",
    "记录", "工作", "一下", "帮我", "给我", "请", "整理", "生成", "创建", "新建", "的", "吧",
)


def content_is_placeholder(text: str, record_type: str) -> bool:
    rest = str(text or "")
    if not rest.strip():
        return True
    aliases = [record_type] if record_type else []
    config = agent_request_plan.RECORD_TYPES.get(record_type) or {}
    aliases.extend(config.get("aliases") or ())
    for alias in sorted({str(a) for a in aliases if a}, key=len, reverse=True):
        rest = rest.replace(alias, "")
    for word in sorted(_PLACEHOLDER_WORDS, key=len, reverse=True):
        rest = rest.replace(word, "")
    return not rest.strip()


def normalize_content(args: dict) -> tuple[str, str, dict]:
    """原地修正 args 的水印字段，返回 (content, raw, watermark_tail)。"""
    content = str(args.get("work_content") or args.get("content") or args.get("description") or "").strip()
    raw = content
    watermark_tail: dict = {}
    if content and multi_image_split.looks_like_watermark_tail(content):
        cleaned, watermark_tail = multi_image_split.split_hint(content)
        if cleaned:
            content = cleaned
        for key, value in watermark_tail.items():
            if not str(args.get(key) or "").strip():
                args[key] = value
    if content:
        content = multi_image_split.scrub_watermark_noise(content)
        content = multi_image_split.scrub_reading_noise(content)
    if content and content_is_placeholder(
        content, _norm_record_type(str(args.get("record_type") or "")) or ""
    ):
        content = ""
        args["work_content"] = ""
        args["content"] = ""
    return content, raw, watermark_tail


def normalize_section_location(args: dict, content: str) -> tuple[str, str, str]:
    """原地修正 args 的 section，返回 (section, location, content)。"""
    section = str(args.get("section") or "").strip()
    if not section:
        section = str(
            args.get("station_part") or args.get("station_location")
            or args.get("acceptance_section") or args.get("work_area") or ""
        ).strip()
        if section:
            args["section"] = section

    process_text = str(args.get("station_process") or "").strip()
    if section and process_text and process_text in section:
        rest = section.replace(process_text, "").strip(" ，,、;；")
        if rest:
            section = rest
            args["section"] = section

    location = str(args.get("location") or "").strip()
    if not content:
        content = str(
            args.get("station_process") or args.get("construction_process")
            or args.get("work_process") or ""
        ).strip()
        if content:
            args["work_content"] = content
            args["content"] = content
    # 🔴 2026-12-10：口语整段「部位+隐蔽验收：1.2.3.4.…」且 section 缺失时，
    # 把首个「验收：」前的部位短语拆给 section，避免渲染层把整段当工序名
    # 合并进部位栏（同日 work_record_field_view 的 overlap 判定为配套防线）。
    if not section and content:
        for _sep in ("隐蔽验收：", "隐蔽验收:", "验收：", "验收:"):
            pos = content.find(_sep)
            if pos > 0:
                head = content[:pos].strip(" ，,、;；")
                if head and len(head) <= 60:
                    section = head
                    args["section"] = section
                break
    return section, location, content
