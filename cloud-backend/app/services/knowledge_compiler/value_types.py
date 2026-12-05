"""ValueType 规范化与确定性值校验。

只依赖 pack 字段的 type_hint/label；不硬编码记录路由。
"""
from __future__ import annotations

import datetime as _dt
import re
from typing import Any

_BASE = {
    "文本": "text",
    "日期": "date",
    "日期时间": "datetime",
    "数字": "number",
    "年月": "year_month",
    "系统无则无": "unknown",
}

_FORMATS = {
    "date": "YYYY-MM-DD",
    "datetime": "YYYY-MM-DD HH:MM",
    "year_month": "YYYY-MM",
}

_NUMBER = re.compile(r"^-?\d+(\.\d+)?$")
_DATE = re.compile(r"^(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})日?$")
_DATETIME = re.compile(r"^(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})日?\s+(\d{1,2})[:：](\d{2})$")
_YEAR_MONTH = re.compile(r"^(\d{4})[-/年](\d{1,2})月?$")


def _enum_values(hint: str) -> list[str]:
    if "（" not in hint or "）" not in hint:
        return []
    text = hint.split("（", 1)[1].rsplit("）", 1)[0]
    values = [part.strip() for part in re.split(r"[/、，]", text)]
    return [value for value in values if value and value != "等"]


def _infer_from_label(label: str) -> tuple[str, float]:
    if any(word in label for word in ("签名", "签章")):
        return "signature", 0.6
    if "是否" in label:
        return "boolean", 0.6
    if "日期" in label:
        return "date", 0.6
    if "时间" in label:
        return "datetime", 0.6
    if any(word in label for word in ("数量", "人数", "次数", "百分比")):
        return "number", 0.6
    return "text", 0.6


def normalize_field(field: dict[str, Any]) -> dict[str, Any]:
    hint = str(field.get("type_hint") or "").strip()
    label = str(field.get("label") or "")
    if hint in _BASE:
        base = _BASE[hint]
        if base == "unknown":
            return {"base": "unknown", "enum_values": [], "format": None,
                    "source": "type_hint", "confidence": 1.0,
                    "unknown_reason": "type_hint=系统无则无"}
        return {"base": base, "enum_values": [], "format": _FORMATS.get(base),
                "source": "type_hint", "confidence": 1.0, "unknown_reason": None}
    if hint.startswith("枚举"):
        values = _enum_values(hint)
        return {"base": "enum" if values else "unknown", "enum_values": values,
                "format": None, "source": "type_hint", "confidence": 1.0,
                "unknown_reason": None if values else "枚举无值"}
    if hint.startswith("文本（"):
        base = "signature" if "签章" in hint else "text"
        return {"base": base, "enum_values": [], "format": None,
                "source": "type_hint", "confidence": 1.0, "unknown_reason": None}
    if hint.startswith("数字（"):
        return {"base": "number", "enum_values": [], "format": None,
                "source": "type_hint", "confidence": 1.0, "unknown_reason": None}
    if hint in ("ask", "auto"):
        base, confidence = _infer_from_label(label)
        return {"base": base, "enum_values": [], "format": _FORMATS.get(base),
                "source": "kind_label_inference", "confidence": confidence,
                "unknown_reason": None}
    if not hint:
        return {"base": "unknown", "enum_values": [], "format": None,
                "source": "unknown", "confidence": 0.0,
                "unknown_reason": "missing_type_hint"}
    return {"base": "unknown", "enum_values": [], "format": None,
            "source": "unknown", "confidence": 0.0,
            "unknown_reason": f"unrecognized_type_hint:{hint}"}


def normalize_fields(fields: list[dict[str, Any]]) -> list[dict[str, Any]]:
    enriched = []
    for field in fields:
        item = dict(field)
        item["value_type"] = normalize_field(field)
        enriched.append(item)
    return enriched


def _parse_date(value: str) -> _dt.date | None:
    match = _DATE.match(value.strip())
    if not match:
        return None
    try:
        return _dt.date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


def _parse_datetime(value: str) -> _dt.datetime | None:
    match = _DATETIME.match(value.strip())
    if not match:
        return None
    try:
        return _dt.datetime(int(match.group(1)), int(match.group(2)), int(match.group(3)),
                            int(match.group(4)), int(match.group(5)))
    except ValueError:
        return None


def validate_value(value: Any, value_type: dict[str, Any], field_label: str = "") -> list[dict[str, Any]]:
    base = str(value_type.get("base") or "unknown")
    text = str(value or "").strip()
    issues: list[dict[str, Any]] = []

    def add(code: str, expected: str, severity: str = "error") -> None:
        issues.append({"code": code, "field": field_label, "value": text,
                       "expected": expected, "severity": severity})

    if base == "unknown":
        add("UNKNOWN_TYPE", "人工复核类型", "warning")
        return issues
    if not text:
        add("EMPTY_VALUE", "非空", "error")
        return issues
    if base == "text":
        return issues
    if base == "signature":
        if text == "待补":
            add("SIGNATURE_PENDING", "签名/盖章", "warning")
        return issues
    if base in ("number", "integer"):
        if not _NUMBER.match(text):
            add("INVALID_NUMBER", "数字")
        elif base == "integer" and "." in text:
            add("INVALID_INTEGER", "整数")
        return issues
    if base == "date":
        if _parse_date(text) is None:
            add("INVALID_DATE", "YYYY-MM-DD")
        return issues
    if base == "datetime":
        if _parse_datetime(text) is None:
            add("INVALID_DATETIME", "YYYY-MM-DD HH:MM")
        return issues
    if base == "year_month":
        match = _YEAR_MONTH.match(text)
        if not match or not (1 <= int(match.group(2)) <= 12):
            add("INVALID_YEAR_MONTH", "YYYY-MM")
        return issues
    if base == "enum":
        values = value_type.get("enum_values") or []
        if text not in values:
            add("INVALID_ENUM", "/".join(values))
        return issues
    if base == "boolean":
        if text not in {"是", "否", "true", "false", "1", "0"}:
            add("INVALID_BOOLEAN", "是/否")
        return issues
    add("UNKNOWN_TYPE", "人工复核类型", "warning")
    return issues


def validate_plan_fields(record_type: str, fields_obj: dict[str, Any],
                         pack: dict[str, Any]) -> list[dict[str, Any]]:
    """校验提案 fields：兼容 form canonical key 与中文 label 两种键。"""
    from app.services import record_field_spec

    label_index = {
        str(field.get("label")): field
        for field in pack.get("objects", {}).get("fields", [])
        if field.get("record_type") == record_type
    }
    issues: list[dict[str, Any]] = []
    for form_code, values in (fields_obj or {}).items():
        if not isinstance(values, dict):
            continue
        canon_to_label: dict[str, str] = {}
        for spec in record_field_spec.fields_of(str(form_code)):
            label = str(spec.get("label") or "")
            if not label or label not in label_index:
                continue
            for key in (spec.get("canonical"), spec.get("key")):
                if key:
                    canon_to_label[str(key)] = label
        for key, value in values.items():
            label = str(key) if str(key) in label_index else canon_to_label.get(str(key))
            if not label:
                continue
            field = label_index[label]
            value_type = normalize_field(field)
            for issue in validate_value(value, value_type, label):
                issue["form"] = str(form_code)
                issue["key"] = str(key)
                issues.append(issue)
    return issues


def validate_fields(record_type: str, fields: dict[str, Any],
                    pack: dict[str, Any]) -> list[dict[str, Any]]:
    index = {
        str(field.get("label")): field
        for field in pack.get("objects", {}).get("fields", [])
        if field.get("record_type") == record_type
    }
    issues: list[dict[str, Any]] = []
    parsed: dict[str, _dt.datetime] = {}
    for label, value in (fields or {}).items():
        field = index.get(str(label))
        if not field:
            continue
        value_type = field.get("value_type") or normalize_field(field)
        issues.extend(validate_value(value, value_type, str(label)))
        if value_type.get("base") == "datetime":
            parsed[str(label)] = _parse_datetime(str(value))  # type: ignore[assignment]
    starts = [(label, value) for label, value in parsed.items() if value and "开始" in label]
    ends = [(label, value) for label, value in parsed.items() if value and "结束" in label]
    for start_label, start_value in starts[:1]:
        for end_label, end_value in ends[:1]:
            if start_value and end_value and start_value > end_value:
                issues.append({"code": "TIME_ORDER", "field": f"{start_label}/{end_label}",
                               "value": f"{start_value} > {end_value}",
                               "expected": "开始 <= 结束", "severity": "error"})
    return issues
