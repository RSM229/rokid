"""Turn 级证据账本：工具结果 → evidence id → claim 级引用校验。

claim 只抽强模式（日期/时间/数量+单位/表号/规则 id），避免把普通叙述当事实。
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any

_FILENAME = re.compile(r"[\w\u4e00-\u9fa5.-]+\.(?:md|xlsx|docx|pdf|html|txt)", re.I)
_DATE = re.compile(r"(20\d{2})[-/年](\d{1,2})[-/月](\d{1,2})日?")
_TIME = re.compile(r"(\d{1,2})[:：](\d{2})")
_QUANTITY = re.compile(r"(\d+(?:\.\d+)?)\s*(人|个|组|根|米|m|吨|t|件|处)")
_FORM_NO = re.compile(r"(市政监|GD-B|AQSZ|GDAQ)[-A-Z0-9.]+", re.I)
_RULE_ID = re.compile(r"rule\.[a-z_.0-9]+", re.I)


@dataclass
class EvidenceItem:
    evidence_id: str
    kind: str
    source_name: str
    source_id: str
    chunk_id: Any = None
    locator: dict[str, Any] = field(default_factory=dict)
    content_chars: int = 0
    content_digest: str = ""
    claim_tokens: set[str] = field(default_factory=set)


def _normalize_claim(claim_type: str, value: str) -> str:
    value = str(value or "").strip()
    if claim_type == "date":
        match = _DATE.search(value)
        if match:
            return f"{int(match.group(1)):04d}-{int(match.group(2)):02d}-{int(match.group(3)):02d}"
    if claim_type == "time":
        match = _TIME.search(value)
        if match:
            return f"{int(match.group(1)):02d}:{int(match.group(2)):02d}"
    if claim_type == "quantity":
        return re.sub(r"\s+", "", value).replace("M", "m").replace("T", "t")
    if claim_type == "form_no":
        return re.sub(r"\s+", "", value).upper()
    if claim_type == "rule_id":
        return value.lower()
    return value


def extract_claims(text: str) -> list[dict[str, Any]]:
    text = str(text or "")
    claims: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    def add(claim_type: str, raw: str, start: int, end: int) -> None:
        value = _normalize_claim(claim_type, raw)
        key = (claim_type, value)
        if not value or key in seen:
            return
        seen.add(key)
        claims.append({"claim_id": f"c{len(claims) + 1}", "type": claim_type,
                       "value": value, "raw": raw, "span": [start, end]})

    for match in _DATE.finditer(text):
        add("date", match.group(0), match.start(), match.end())
    for match in _TIME.finditer(text):
        add("time", match.group(0), match.start(), match.end())
    for match in _QUANTITY.finditer(text):
        add("quantity", match.group(0), match.start(), match.end())
    for match in _FORM_NO.finditer(text):
        add("form_no", match.group(0), match.start(), match.end())
    for match in _RULE_ID.finditer(text):
        add("rule_id", match.group(0), match.start(), match.end())
    return claims


class EvidenceLedger:
    def __init__(self) -> None:
        self._items: list[EvidenceItem] = []
        self._seen: set[tuple] = set()

    def add_result(self, tool: str, result: dict[str, Any]) -> None:
        citations = [c for c in (result.get("citations") or []) if isinstance(c, dict)]
        content = str(result.get("reply") or "")
        try:
            content += "\n" + json.dumps(result.get("data") or {}, ensure_ascii=False)
        except (TypeError, ValueError):
            pass
        content = content[:8000]
        digest = hashlib.sha256(content.encode()).hexdigest()[:16]
        tokens = {claim["value"] for claim in extract_claims(content)}
        if not citations and tool not in {"final", "ask_user"} and not tool.startswith("skill"):
            self._items.append(EvidenceItem(
                evidence_id=f"ev_{len(self._items) + 1}",
                kind="tool_result",
                source_name=tool,
                source_id=tool,
                content_chars=len(content),
                content_digest=digest,
                claim_tokens=tokens,
            ))
        for citation in citations:
            source_name = str(citation.get("source_name") or citation.get("source_id") or "").strip()
            source_id = str(citation.get("source_id") or "").strip()
            key = (tool, citation.get("kind"), source_name, source_id, citation.get("chunk_id"))
            if key in self._seen:
                continue
            self._seen.add(key)
            self._items.append(EvidenceItem(
                evidence_id=f"ev_{len(self._items) + 1}",
                kind=str(citation.get("kind") or "knowledge"),
                source_name=source_name,
                source_id=source_id,
                chunk_id=citation.get("chunk_id"),
                locator=citation.get("locator") or {},
                content_chars=len(content),
                content_digest=digest,
                claim_tokens=tokens,
            ))

    @property
    def items(self) -> list[dict[str, Any]]:
        return [
            {"evidence_id": item.evidence_id, "kind": item.kind,
             "source_name": item.source_name, "source_id": item.source_id,
             "chunk_id": item.chunk_id, "locator": item.locator,
             "content_chars": item.content_chars, "content_digest": item.content_digest,
             "claim_token_count": len(item.claim_tokens)}
            for item in self._items
        ]

    def names(self) -> set[str]:
        return {item.source_name for item in self._items if item.source_name}


def verify_citation(reply: str, ledger: EvidenceLedger) -> dict[str, Any]:
    """兼容旧接口：只校验文件名是否出现。"""
    text = str(reply or "")
    items = ledger.items
    if not items:
        return {"status": "no_retrieval", "mentioned": [], "unknown": []}
    names = ledger.names()
    mentioned = sorted(name for name in names if name and name in text)
    unknown = sorted({
        name for name in _FILENAME.findall(text)
        if not any(name == known or name.endswith(known) or known.endswith(name)
                   for known in names)
    })
    if unknown:
        status = "unknown_source"
    elif mentioned:
        status = "verified"
    else:
        status = "unverified"
    return {"status": status, "mentioned": mentioned, "unknown": unknown}


def claim_gate(reply: str, claim_status: dict[str, Any]) -> dict[str, Any]:
    """最终回答门禁：critical claim 无证据时 blocked，并在正文前置警告。"""
    status = str((claim_status or {}).get("status") or "")
    unsupported = int((claim_status or {}).get("unsupported_critical") or 0)
    claims = (claim_status or {}).get("claims") or []
    critical = [claim for claim in claims
                if claim.get("type") in {"date", "time", "quantity", "form_no", "rule_id"}]
    bad = [claim for claim in critical if claim.get("status") == "unsupported"]
    if status == "unsupported_claim" or unsupported or bad:
        values = "、".join(str(claim.get("value")) for claim in bad[:5]) or "数字/日期/表号/规则"
        warning = f"【证据校验未通过】以下事实未绑定到工具证据：{values}。请补充来源或改口。"
        # 🔴 2026-12-09：这是内部质量门禁信号，只进结构化字段供日志/调试，
        # 绝不拼进 reply——用户看到「请补充来源或改口」只会莫名其妙。
        # blocked 仍为 True，调用方据此决定是否拦截，但正文保持模型原话。
        return {"blocked": True, "warning": warning,
                "reply": str(reply or ""), "claims": bad}
    if status in {"partial", "ambiguous_claims"}:
        return {"blocked": False,
                "warning": "【证据提示】部分事实存在多来源或未完全绑定，请核对引用。",
                "reply": str(reply or ""), "claims": []}
    return {"blocked": False, "warning": "", "reply": str(reply or ""), "claims": []}


def verify_claims(reply: str, ledger: EvidenceLedger, user_text: str = "") -> dict[str, Any]:
    claims = extract_claims(reply)
    user_values = {claim["value"] for claim in extract_claims(user_text)}
    items = ledger._items
    for claim in claims:
        if claim["value"] in user_values:
            claim["evidence_ids"] = ["user"]
            claim["status"] = "user_provided"
            continue
        matches = [item.evidence_id for item in items if claim["value"] in item.claim_tokens]
        digests = {item.content_digest for item in items if claim["value"] in item.claim_tokens}
        claim["evidence_ids"] = matches
        claim["status"] = ("supported" if len(digests) == 1
                           else "ambiguous" if len(digests) > 1
                           else "unsupported")
    supported = sum(1 for claim in claims if claim["status"] in {"supported", "user_provided"})
    user_provided = sum(1 for claim in claims if claim["status"] == "user_provided")
    unsupported = [claim for claim in claims if claim["status"] == "unsupported"]
    ambiguous = sum(1 for claim in claims if claim["status"] == "ambiguous")
    critical_types = {"date", "time", "quantity", "form_no", "rule_id"}
    critical_unsupported = [claim for claim in unsupported if claim["type"] in critical_types]
    if not items:
        status = "no_retrieval"
    elif not claims:
        status = "no_claims"
    elif critical_unsupported:
        status = "unsupported_claim"
    elif supported == 0 and ambiguous:
        status = "ambiguous_claims"
    elif supported == 0:
        status = "unsupported_claim"
    elif ambiguous:
        status = "partial"
    else:
        status = "verified"
    denominator = supported + len(unsupported) + ambiguous
    precision = round(supported / denominator, 4) if denominator else None
    recall = round(supported / len(claims), 4) if claims else None
    return {
        "status": status,
        "claims": claims,
        "metrics": {
            "checkable_claims": len(claims),
            "supported": supported,
            "user_provided": user_provided,
            "unsupported": len(unsupported),
            "ambiguous": ambiguous,
            "citation_precision": precision,
            "citation_recall": recall,
        },
        "unsupported_critical": len(critical_unsupported),
    }
