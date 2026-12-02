"""文档/文本 → 多条工作记录候选。

链路：解析块（页/工作表/行）→ 规则抽取 + LLM 分块抽取 → 去重归一 → 审核计划。
写边界：本模块只产出候选，不直接建工作记录；确认后仍走 AgentReviewPlan。
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import date, datetime
from typing import Any

from app.services import record_field_spec

logger = logging.getLogger(__name__)

RECORD_TYPES = ("巡视", "旁站", "验收", "见证")
TYPE_KEYWORDS = {
    "旁站": ("旁站",),
    "验收": ("验收", "隐蔽验收", "检验批", "分项验收"),
    "见证": ("见证", "取样", "送检", "封样"),
    "巡视": ("巡视", "巡检", "巡查"),
}
MAX_CANDIDATES = 50
MAX_LLM_CHARS = 6000
MAX_LLM_CHUNKS = 8

FIELD_ALIASES = {
    "date": ("日期", "记录日期", "检查日期", "时间", "拍摄时间"),
    "type": ("类型", "记录类型", "工作类型", "类别", "事项类型"),
    "section": ("部位", "施工部位", "单位工程", "区域", "施工区域", "检查部位", "工程部位"),
    "location": ("位置", "地点", "具体位置", "楼层"),
    "content": ("内容", "工作内容", "施工内容", "检查内容", "事项", "描述", "情况", "工作事项"),
    "problems": ("问题", "发现问题", "存在问题", "隐患", "问题描述"),
    "treatment": ("处理", "处理意见", "整改", "措施", "处理措施", "整改情况"),
    "personnel": ("人员", "记录人", "检查人", "监理人员", "责任人", "施工人员"),
}
DATE_PATTERNS = (
    re.compile(r"(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})日?"),
    re.compile(r"(?<!\d)(\d{1,2})[-/.月](\d{1,2})日?"),
)


def _clean(value: Any, limit: int = 2000) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:limit]


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()[:16]


def _cell_by_alias(cells: dict, aliases: tuple[str, ...]) -> str:
    for key, value in cells.items():
        if any(alias in str(key) for alias in aliases):
            if _clean(value):
                return _clean(value)
    return ""


def normalize_record_type(value: str, fallback_text: str = "") -> tuple[str, float]:
    text = f"{value or ''} {fallback_text or ''}"
    for record_type, keywords in TYPE_KEYWORDS.items():
        if any(keyword in text for keyword in keywords):
            return record_type, 0.9 if value else 0.65
    return "待定", 0.0


def normalize_date(value: str, default_year: int) -> str:
    text = _clean(value, 64)
    if not text:
        return ""
    for idx, pattern in enumerate(DATE_PATTERNS):
        match = pattern.search(text)
        if not match:
            continue
        try:
            if idx == 0:
                year, month, day = (int(part) for part in match.groups())
            else:
                month, day = (int(part) for part in match.groups())
                year = default_year
            return date(year, month, day).isoformat()
        except ValueError:
            continue
    return ""


def _time_range(text: str) -> tuple[str, str]:
    match = re.search(r"(\d{1,2})[:：](\d{2})\s*(?:-|~|—|至)\s*(\d{1,2})[:：](\d{2})", text)
    if match:
        return f"{int(match.group(1)):02d}:{match.group(2)}", f"{int(match.group(3)):02d}:{match.group(4)}"
    match = re.search(r"(\d{1,2})[:：](\d{2})", text)
    if match:
        return f"{int(match.group(1)):02d}:{match.group(2)}", ""
    return "", ""


def _missing(candidate: dict) -> list[str]:
    missing = []
    if not candidate.get("date"):
        missing.append("日期")
    if not candidate.get("section") and not candidate.get("location"):
        missing.append("部位")
    if not _clean(candidate.get("content")):
        missing.append("工作内容")
    return missing


def _candidate(
    *, record_type: str, record_type_confidence: float, date_value: str = "",
    start_time: str = "", end_time: str = "", section: str = "", location: str = "",
    content: str = "", problems: str = "", treatment: str = "", personnel: str = "",
    source: dict | None = None, confidence: float = 0.7,
) -> dict:
    item = {
        "record_type": record_type,
        "record_type_confidence": record_type_confidence,
        "date": date_value,
        "start_time": start_time,
        "end_time": end_time,
        "section": _clean(section, 128),
        "location": _clean(location, 256),
        "content": _clean(content),
        "problems": _clean(problems),
        "treatment": _clean(treatment),
        "personnel": _clean(personnel, 128),
        "source": source or {},
        "confidence": confidence,
    }
    item["missing_fields"] = _missing(item)
    return item


_SECTION_RE = re.compile(r"^[一二三四五六七八九十]+、?$")
_PLAN_SECTION_RE = re.compile(r"明天计划|次日计划|明日计划|明日施工计划")
_SHEET_DATE_RE = re.compile(r"(?:(20\d{2})[-/年])?\s*(\d{1,2})\s*[.\-月]\s*(\d{1,2})\s*日?")


def _report_date(value: str, default_year: int) -> str:
    match = _SHEET_DATE_RE.search(str(value or ""))
    if not match:
        return ""
    year = int(match.group(1) or default_year)
    try:
        return date(year, int(match.group(2)), int(match.group(3))).isoformat()
    except ValueError:
        return ""


def extract_from_daily_report(
    blocks: list[dict], filename: str, file_hash: str, default_year: int,
) -> list[dict]:
    """施工日报（分部分项 + 序号行）→ 一条序号一行候选；「明天计划」不入库。"""
    if not blocks:
        return []
    header_keys = set()
    for block in blocks[:3]:
        header_keys.update(str(key) for key in (block.get("cells") or {}).keys())
    if not any("施工部位" in key for key in header_keys):
        return []
    if not any("序号" in key for key in header_keys):
        return []

    items: list[dict] = []
    current_section = ""
    active = True
    seen_plan = False
    for block in blocks:
        cells = block.get("cells") or {}
        no = _cell_by_alias(cells, ("序号",))
        part = _cell_by_alias(cells, ("施工部位", "部位"))
        if not no and not part:
            continue
        if _SECTION_RE.match(no) and part:
            if _PLAN_SECTION_RE.search(part):
                seen_plan = True  # 「明天计划」之后即使再出现一、二、也不再是当日记录
            current_section = part
            active = not seen_plan
            continue
        if not active or not no.isdigit() or not part:
            continue
        machinery = _cell_by_alias(cells, ("机械", "机械设备"))
        personnel = _cell_by_alias(cells, ("人员", "作业人员"))
        content = part
        if machinery:
            content = f"{content}；机械：{machinery}"
        record_type, type_confidence = normalize_record_type("", part)
        date_value = _report_date(block.get("sheet") or "", default_year) or _report_date(
            filename, default_year,
        )
        items.append(_candidate(
            record_type=record_type,
            record_type_confidence=type_confidence,
            date_value=date_value,
            section=current_section,
            content=content,
            personnel=personnel,
            source={
                "file": block.get("file") or filename, "file_hash": file_hash,
                "sheet": block.get("sheet"), "row": block.get("row"),
                "page": None, "excerpt": _clean(block.get("text") or content, 400),
            },
            confidence=0.7 if record_type != "待定" else 0.55,
        ))
    return items


def extract_from_tables(
    blocks: list[dict], filename: str, file_hash: str, default_year: int,
) -> list[dict]:
    """表格行规则抽取：一行一条候选。"""
    items: list[dict] = []
    for block in blocks:
        if block.get("kind") != "row":
            continue
        cells = block.get("cells") if isinstance(block.get("cells"), dict) else {}
        if not cells:
            continue
        text = block.get("text") or " | ".join(str(v) for v in cells.values())
        raw_type = _cell_by_alias(cells, FIELD_ALIASES["type"])
        record_type, type_confidence = normalize_record_type(raw_type, text if not raw_type else "")
        content = _cell_by_alias(cells, FIELD_ALIASES["content"]) or text
        date_value = normalize_date(_cell_by_alias(cells, FIELD_ALIASES["date"]), default_year)
        section = _cell_by_alias(cells, FIELD_ALIASES["section"])
        location = _cell_by_alias(cells, FIELD_ALIASES["location"])
        start_time, end_time = _time_range(
            f"{_cell_by_alias(cells, FIELD_ALIASES['date'])} {text}"
        )
        candidate = _candidate(
            record_type=record_type,
            record_type_confidence=type_confidence,
            date_value=date_value, start_time=start_time, end_time=end_time,
            section=section, location=location, content=content,
            problems=_cell_by_alias(cells, FIELD_ALIASES["problems"]),
            treatment=_cell_by_alias(cells, FIELD_ALIASES["treatment"]),
            personnel=_cell_by_alias(cells, FIELD_ALIASES["personnel"]),
            source={
                "file": block.get("file") or filename, "file_hash": file_hash,
                "sheet": block.get("sheet"), "row": block.get("row"),
                "page": None, "excerpt": _clean(text, 400),
            },
            confidence=0.78,
        )
        items.append(candidate)
    return items


def _parse_json_array(raw: str) -> list[dict]:
    text = str(raw or "").strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1]
    if text.endswith("```"):
        text = text[:-3].strip()
    if text.lower().startswith("json"):
        text = text[4:].strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\[[\s\S]*\]", text)
        if not match:
            return []
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            return []
    if isinstance(data, dict):
        data = data.get("items") or data.get("records") or []
    return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []


def extract_from_text_blocks(
    blocks: list[dict], filename: str, file_hash: str, default_year: int,
) -> list[dict]:
    """文本行规则兜底：行内有日期 + 类型关键词才成为候选，避免 AI 不可用时全空。"""
    items: list[dict] = []
    for block in blocks:
        if block.get("kind") not in ("page", "text"):
            continue
        for line in str(block.get("text") or "").splitlines():
            line = _clean(line, 1000)
            if len(line) < 8:
                continue
            record_type, type_confidence = normalize_record_type("", line)
            date_value = normalize_date(line, default_year)
            if record_type == "待定" or not date_value:
                continue
            start_time, end_time = _time_range(line)
            candidate = _candidate(
                record_type=record_type, record_type_confidence=type_confidence,
                date_value=date_value, start_time=start_time, end_time=end_time,
                content=line,
                source={
                    "file": block.get("file") or filename, "file_hash": file_hash,
                    "page": block.get("page"), "sheet": block.get("sheet"),
                    "row": None, "excerpt": line[:400],
                },
                confidence=0.62,
            )
            items.append(candidate)
    return items


async def extract_with_llm(
    text: str, filename: str, file_hash: str, default_year: int,
) -> list[dict]:
    """自由文本/不规范表格交给模型分块抽取；失败返回空，由规则兜底。"""
    if not text.strip():
        return []
    from app.services.ai_client import ai_client

    system = (
        "你是监理工作记录整理助手。从材料中抽取独立的工作事项，输出严格 JSON 数组。"
        "每条对象字段：record_type（巡视/旁站/验收/见证/待定）、date（YYYY-MM-DD）、"
        "start_time（HH:MM 或空）、end_time（HH:MM 或空）、section（施工部位）、"
        "location（具体位置）、content（工作内容，保留原文关键细节）、problems（发现问题）、"
        "treatment（处理意见）、personnel（人员）、confidence（0-1）、"
        "excerpt（支撑该条的原文片段，200 字内）。"
        "规则：一条记录 = 一个日期+部位+类型+独立事项；同类型不同日期/部位/时间必须拆多条；"
        "汇总性描述不要拆碎，归入最接近事项；只使用原文事实，禁止补数字、补部位、补结论；"
        "类型不确定填“待定”。不要输出 Markdown。"
    )
    chunks = [text[idx:idx + MAX_LLM_CHARS] for idx in range(0, len(text), MAX_LLM_CHARS)]
    results: list[dict] = []
    for chunk in chunks[:MAX_LLM_CHUNKS]:
        try:
            raw = await ai_client.chat_completion(
                [{"role": "system", "content": system},
                 {"role": "user", "content": f"材料《{filename}》片段：\n{chunk}"}],
                temperature=0.1, max_tokens=2400,
            )
            parsed = _parse_json_array(raw)
        except Exception as exc:  # noqa: BLE001
            logger.warning("文档记录抽取失败（%s）：%s", filename, exc)
            continue
        for item in parsed:
            record_type, type_confidence = normalize_record_type(
                str(item.get("record_type") or ""), str(item.get("content") or ""),
            )
            date_value = normalize_date(str(item.get("date") or ""), default_year)
            candidate = _candidate(
                record_type=record_type,
                record_type_confidence=float(item.get("record_type_confidence") or type_confidence or 0),
                date_value=date_value,
                start_time=str(item.get("start_time") or ""),
                end_time=str(item.get("end_time") or ""),
                section=str(item.get("section") or ""),
                location=str(item.get("location") or ""),
                content=str(item.get("content") or ""),
                problems=str(item.get("problems") or ""),
                treatment=str(item.get("treatment") or ""),
                personnel=str(item.get("personnel") or ""),
                source={
                    "file": filename, "file_hash": file_hash,
                    "page": item.get("page"), "sheet": item.get("sheet"),
                    "row": item.get("row"),
                    "excerpt": _clean(item.get("excerpt") or "", 400),
                },
                confidence=float(item.get("confidence") or 0.7),
            )
            results.append(candidate)
    return results


def dedupe_candidates(items: list[dict]) -> list[dict]:
    merged: dict[str, dict] = {}
    for item in items:
        key = "|".join((
            item.get("record_type") or "待定",
            item.get("date") or "",
            item.get("section") or item.get("location") or "",
            item.get("start_time") or "",
            _sha(_clean(item.get("content"))[:60]),
        ))
        current = merged.get(key)
        if current is None:
            merged[key] = item
            continue
        for field in ("problems", "treatment", "personnel", "location", "end_time"):
            if not current.get(field) and item.get(field):
                current[field] = item[field]
        current["confidence"] = max(float(current.get("confidence") or 0), float(item.get("confidence") or 0))
        current["record_type_confidence"] = max(
            float(current.get("record_type_confidence") or 0),
            float(item.get("record_type_confidence") or 0),
        )
        if item.get("source", {}).get("excerpt") and not current.get("source", {}).get("excerpt"):
            current["source"] = item["source"]
    ordered = sorted(
        merged.values(),
        key=lambda item: (item.get("date") or "9999", item.get("start_time") or "99:99"),
    )
    return ordered[:MAX_CANDIDATES]


async def extract_candidates(
    *, filename: str, text: str, blocks: list[dict] | None = None,
    tables: list[dict] | None = None, file_hash: str = "",
) -> list[dict]:
    """规则优先，LLM 补充；同一候选去重合并。"""
    default_year = datetime.now().year
    normalized_blocks = blocks or []
    if not normalized_blocks and text.strip():
        normalized_blocks = [{"id": "text:1", "kind": "text", "text": text}]
    # 施工日报是「分部分项 + 序号行」的版式，不是一行一条监理记录；
    # 命中日报表头时按日报解析，否则退回通用表头映射。
    rules = extract_from_daily_report(normalized_blocks, filename, file_hash, default_year)
    if not rules:
        rules = extract_from_tables(normalized_blocks, filename, file_hash, default_year)
    text_rules = extract_from_text_blocks(
        normalized_blocks, filename, file_hash, default_year,
    )
    # 表格已能结构化时，LLM 只处理非表格文本段落，避免重复
    llm_items: list[dict] = []
    grouped: dict[str, list[str]] = {}
    for block in normalized_blocks:
        if block.get("kind") not in ("page", "text"):
            continue
        text_value = _clean(block.get("text"), 20000)
        if text_value:
            grouped.setdefault(str(block.get("file") or filename), []).append(text_value)
    for file_name, texts in grouped.items():
        llm_items.extend(await extract_with_llm(
            "\n\n".join(texts), file_name, file_hash, default_year,
        ))
    # 文本规则只在 LLM 没结果时兜底，避免同一行被规则和模型各抽一次
    if llm_items:
        return dedupe_candidates(rules + llm_items)
    return dedupe_candidates(rules + text_rules)


def build_plan(candidates: list[dict], filename: str, request_text: str = "") -> dict:
    """把候选转成 AgentReviewPlan（schema_version=1），一条候选一个 event。"""
    events = []
    for index, item in enumerate(candidates, 1):
        record_type = item["record_type"]
        form_code = record_field_spec.form_for_record_type(record_type) if record_type != "待定" else None
        title = _clean(
            f"{record_type if record_type != '待定' else '待定'} "
            f"{item.get('section') or item.get('location') or ''} "
            f"{item.get('content') or ''}"[:40]
        )
        events.append({
            "id": f"import_{index}",
            "title": title or f"导入事项 {index}",
            "location": item.get("location") or item.get("section") or "",
            "content": item.get("content") or "",
            "date": item.get("date") or "",
            "date_confirmed": bool(item.get("date")),
            "evidence_ids": [],
            "forms": [form_code] if form_code else [],
            "record_type": record_type,
            "record_type_confidence": float(item.get("record_type_confidence") or 0),
            "record_type_confirmed": record_type != "待定",
            "import_simple": True,
            "section": item.get("section") or "",
            "start_time": item.get("start_time") or "",
            "end_time": item.get("end_time") or "",
            "fields": {},
            "source": item.get("source") or {},
            "import_confidence": item.get("confidence") or 0,
            "missing_fields": item.get("missing_fields") or [],
            "problems": item.get("problems") or "",
            "treatment": item.get("treatment") or "",
            "personnel": item.get("personnel") or "",
        })
    return {
        "schema_version": 1,
        "request_text": request_text or f"从《{filename or '导入材料'}》整理 {len(events)} 条工作记录",
        "evidence": [],
        "events": events,
        "unassigned_ids": [],
    }
