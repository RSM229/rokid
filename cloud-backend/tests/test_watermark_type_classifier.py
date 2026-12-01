"""水印内容模型判型（2026-11-30）。"""
import asyncio
import json

from app.services import agent_vision_signals, model_gateway, watermark_type_classifier as wtc

MATERIAL = """【图片 1】
【水印】内容：四层柱钢筋隐蔽验收；部位：四层柱；天气：晴 28℃
【水印识别原文】施工内容：四层柱钢筋隐蔽验收
【图片内容观察】现场有参验人员，未见举牌

【图片 2】
【水印】内容：9m钢板桩收方；部位：建材纵一路
【水印识别原文】施工内容：9m钢板桩收方
"""


def test_extract_watermark_texts():
    items = agent_vision_signals.extract_watermark_texts(MATERIAL, 2)
    assert [x["index"] for x in items] == [1, 2]
    assert "四层柱钢筋隐蔽验收" in items[0]["text"]
    assert "9m钢板桩收方" in items[1]["text"]
    assert agent_vision_signals.extract_watermark_texts("没有图片块", 2) == []


def test_material_from_evidence():
    evidence = [{
        "kind": "image",
        "watermarkItems": [
            {"label": "识别文字", "value": "钢筋原材取样送检"},
            {"label": "部位", "value": "三层梁板"},
        ],
        "watermarkFields": {"section": "三层梁板"},
        "note": "OCR文字：钢筋原材取样送检 · 图片观察：现场钢筋堆场",
    }]
    material, n = wtc.material_from_evidence(evidence)
    assert n == 1
    assert "【图片 1】" in material
    assert "钢筋原材取样送检" in material
    assert wtc.material_from_evidence([]) == ("", 0)


def test_judge_from_evidence(monkeypatch):
    seen = {}

    async def fake_chat(messages, **kwargs):
        seen.update(kwargs)
        return json.dumps({"items": [{
            "index": 1, "record_type": "见证",
            "reason": "水印写明钢筋原材取样送检", "confidence": 0.92,
        }]}, ensure_ascii=False), None

    monkeypatch.setattr(model_gateway, "chat_completion", fake_chat)
    evidence = [{"kind": "image", "watermarkItems": [
        {"label": "识别文字", "value": "钢筋原材取样送检"},
    ]}]
    out = asyncio.run(wtc.judge_from_evidence(
        evidence, provider="local", model="deepseek-v4.1-flash"))
    assert out and out["record_type"] == "见证"
    assert seen["provider"] == "local" and seen["model"] == "deepseek-v4.1-flash"


def test_judge_acceptance(monkeypatch):
    seen = {}

    async def fake_chat(messages, **kwargs):
        seen.update(kwargs)
        return json.dumps({"items": [{
            "index": 1, "record_type": "验收",
            "reason": "水印写明四层柱钢筋隐蔽验收", "confidence": 0.95,
        }]}, ensure_ascii=False), None

    monkeypatch.setattr(model_gateway, "chat_completion", fake_chat)
    out = asyncio.run(wtc.judge(MATERIAL, n_images=2, provider="bailian", model="qwen3.7-plus"))
    assert out and out["record_type"] == "验收"
    assert seen["provider"] == "bailian" and seen["model"] == "qwen3.7-plus"


def test_judge_mixed_types_falls_back(monkeypatch):
    async def fake_chat(messages, **kwargs):
        return json.dumps({"items": [
            {"index": 1, "record_type": "验收", "confidence": 0.9},
            {"index": 2, "record_type": "巡视", "confidence": 0.9},
        ]}, ensure_ascii=False), None

    monkeypatch.setattr(model_gateway, "chat_completion", fake_chat)
    assert asyncio.run(wtc.judge(MATERIAL, n_images=2)) is None


def test_judge_unknown_or_low_confidence_falls_back(monkeypatch):
    async def fake_chat(messages, **kwargs):
        return json.dumps({"items": [{
            "index": 1, "record_type": "待定", "confidence": 0.8,
        }]}, ensure_ascii=False), None

    monkeypatch.setattr(model_gateway, "chat_completion", fake_chat)
    assert asyncio.run(wtc.judge(MATERIAL, n_images=2)) is None


def test_judge_bad_json_falls_back(monkeypatch):
    async def fake_chat(messages, **kwargs):
        return "我看了一下，应该是验收吧", None

    monkeypatch.setattr(model_gateway, "chat_completion", fake_chat)
    assert asyncio.run(wtc.judge(MATERIAL, n_images=2)) is None
