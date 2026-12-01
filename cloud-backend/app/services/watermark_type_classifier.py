"""用水印文字让模型判断「这条照片属于哪种工作记录」。

用户选定方案：模型读水印判类型（2026-11-30）。只做类型判定，不落库；
失败 / 判不出 / 多图不同类型时返回 None，由调用方回退原有链路
（追问类型 / 待定 / 视觉分组），不改变既有行为。

「各自走各自的」：模型与供应商跟随本轮用户所选（req.provider / req.model），
不跨端点调用，也不重启本地推理服务。
"""
from __future__ import annotations

import json
import logging
import re

from app.services import agent_tools, agent_vision_signals, model_gateway

logger = logging.getLogger(__name__)

_TYPES = ("巡视", "旁站", "验收", "见证", "平行检验", "起重机械安拆检查")
_DEFAULT_MODEL = "deepseek-v4.1-flash"
_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.I)

_SYSTEM = """你是工程监理现场照片的记录类型判定助手。只根据给出的水印/素材文字，判断照片应归入哪种工作记录类型。
可选类型：巡视、旁站、验收、见证、平行检验、起重机械安拆检查、待定。
判定口径：
- 验收：水印写明××验收、隐蔽验收、检验批验收、举牌验收、自检合格/监理验收合格。
- 旁站：关键工序正在施工（混凝土浇筑、土方回填压实、桩基施工、顶管、沥青摊铺等），监理连续旁站。
- 见证：取样、封样、送检、材料/构配件进场验收、材料单据。
- 巡视：日常巡查、安全质量检查、进度形象、收方/计量复核、隐患整改复查。
- 平行检验：监理独立实测读数、平行检查、实测实量。
- 起重机械安拆检查：塔吊/起重机械安装、拆卸、顶升加节。
- 待定：信息不足、会议交底、无法判断。
补充口径（2026-12-01 实测纠正）：
- 「混凝土浇筑」「开挖」「铺管」「回填」只是施工内容，单凭施工内容不能判旁站；
  只有水印/画面明确写了「旁站」或「关键工序旁站」时才判旁站。
- 现场随手拍的施工照片（有沟槽、管道、机械、工人）更适合巡视；
  除非照片里有验收公示牌、验收记录字样。
- 同时出现多种类型特征时，选证据最明确的那一种，并把理由写在水印原文里；
  实在冲突再给待定。
严格只输出 JSON，不要 Markdown、不要解释：
{"items":[{"index":1,"record_type":"验收","reason":"水印写明四层柱钢筋隐蔽验收","confidence":0.95}]}
index 必须与输入一一对应。"""


def _parse_json(text: str) -> dict | None:
    raw = _FENCE.sub("", (text or "").strip()).strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        obj = json.loads(raw[start:end + 1])
    except (ValueError, TypeError):
        return None
    return obj if isinstance(obj, dict) else None


def _normalize(value: object) -> str | None:
    rtype = agent_tools._norm_split_record_type(str(value or ""))
    if rtype == "待定" or rtype not in _TYPES:
        return None
    return rtype


def material_from_evidence(evidence: list[dict] | None) -> tuple[str, int]:
    """把前端证据项里的水印文字拼成 judge() 可消费的逐图素材。

    带图请求的主链路是 request-plan → review-plans，未必调用 /agent/chat；
    那一链路的证据是结构化 ``watermarkItems`` / ``watermarkFields`` / ``note``，
    而不是 ``【图片 N】`` 素材块。这里统一转成同一套逐图块，保证两条链路
    都走同一个模型判型口径。
    """
    blocks: list[str] = []
    index = 0
    for item in evidence or []:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "").strip()
        if kind and kind != "image":
            continue
        segments: list[str] = []
        wm_items = item.get("watermarkItems")
        if isinstance(wm_items, list):
            for row in wm_items[:30]:
                if not isinstance(row, dict):
                    continue
                label = str(row.get("label") or "").strip()
                value = str(row.get("value") or "").strip()
                if value:
                    segments.append((label + "：" if label else "") + value)
        fields = item.get("watermarkFields")
        if isinstance(fields, dict):
            for key, value in fields.items():
                if key.startswith("label:") or not value:
                    continue
                segments.append(f"{key}：{value}")
        note = str(item.get("note") or "").strip()
        if note:
            segments.append(note)
        text = "；".join(dict.fromkeys(segments))[:2000]
        if not text:
            continue
        index += 1
        blocks.append(f"【图片 {index}】\n【水印识别原文】{text}")
    return "\n\n".join(blocks), index


def _image_items(evidence: list[dict] | None) -> list[dict]:
    return [item for item in (evidence or [])
            if isinstance(item, dict)
            and (not str(item.get("kind") or "").strip() or str(item.get("kind") or "").strip() == "image")]


async def judge_each(
    evidence: list[dict] | None,
    *,
    provider: str | None = None,
    model: str | None = None,
) -> dict | None:
    """逐张判型再汇总：不同类型时给出分组，且计划级类型置空。

    双图放一起判，模型会把两张的文字混着读（2026-12-01 实测：一张验收、一张
    混凝土浇筑，被统一判成验收）。逐张判 + 分组才能让每个事项带上自己的类型。

    返回：
      - 单类型批次：{"record_type", "confidence", "reason", "items"}
      - 多类型批次：{"record_type": None, "groups": [{"record_type", "indexes"}]}
      - 全部判不出：None（回退追问/待定链路）
    """
    items = _image_items(evidence)
    if not items:
        return None
    results: list[dict | None] = []
    for item in items:
        material, n = material_from_evidence([item])
        results.append(await judge(material, n_images=n, provider=provider, model=model) if material else None)
    judged = [r for r in results if r]
    if not judged:
        return None
    for item, result in zip(items, results):
        item["record_type"] = (result or {}).get("record_type") or ""
    groups: dict[str, list[int]] = {}
    for index, result in enumerate(results):
        if result:
            groups.setdefault(result["record_type"], []).append(index)
    if not groups:
        return None
    if len(groups) == 1:
        only = next(iter(groups))
        best = max((r for r in judged if r["record_type"] == only),
                   key=lambda r: r.get("confidence") or 0)
        return {
            "record_type": only,
            "reason": best.get("reason", ""),
            "confidence": best.get("confidence", 0),
            "items": judged,
            "model": model or _DEFAULT_MODEL,
        }
    return {
        "record_type": None,
        "groups": [{"record_type": k, "indexes": v} for k, v in groups.items()],
        "items": judged,
        "model": model or _DEFAULT_MODEL,
    }


async def judge_from_evidence(
    evidence: list[dict] | None,
    *,
    provider: str | None = None,
    model: str | None = None,
) -> dict | None:
    """从 request-plan 的结构化证据里读水印判类型（单类型批次）。"""
    out = await judge_each(evidence, provider=provider, model=model)
    return out if out and out.get("record_type") else None


async def judge(
    material: str,
    *,
    n_images: int = 1,
    provider: str | None = None,
    model: str | None = None,
) -> dict | None:
    """读水印文字判类型；返回 {"record_type", "reason", "confidence", "items"} 或 None。

    多图判出多种类型时返回 None（交给既有分组链路），避免把跨类型照片塞进一条。
    """
    items = agent_vision_signals.extract_watermark_texts(material, n_images)
    if not items:
        return None
    try:
        raw, _config = await model_gateway.chat_completion(
            [
                {"role": "system", "content": _SYSTEM},
                {"role": "user", "content": json.dumps({"items": items}, ensure_ascii=False)},
            ],
            temperature=0,
            max_tokens=800,
            provider=provider,
            model=model or _DEFAULT_MODEL,
        )
    except Exception:  # noqa: BLE001 —— 判型失败绝不能阻断建档
        logger.warning("水印判型模型调用失败，回退原链路", exc_info=True)
        return None

    obj = _parse_json(raw)
    rows = obj.get("items") if isinstance(obj, dict) else None
    if not isinstance(rows, list) or not rows:
        return None
    judged: list[dict] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        rtype = _normalize(row.get("record_type"))
        try:
            confidence = float(row.get("confidence") or 0)
        except (TypeError, ValueError):
            confidence = 0.0
        judged.append({
            "index": row.get("index"),
            "record_type": rtype,
            "reason": str(row.get("reason") or "")[:160],
            "confidence": confidence,
            "text": str(row.get("text") or ""),
        })
    valid = [x for x in judged if x["record_type"] and x["confidence"] >= 0.6]
    if not valid:
        return None
    types = {x["record_type"] for x in valid}
    if len(types) > 1:
        return None
    best = max(valid, key=lambda x: x["confidence"])
    return {
        "record_type": best["record_type"],
        "reason": best["reason"],
        "confidence": best["confidence"],
        "items": judged,
        "model": model or _DEFAULT_MODEL,
    }
