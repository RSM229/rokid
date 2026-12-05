"""v3 RAG baseline：rag_index(knowledge_doc, top5) + 同一模型，无工具。

在容器内运行：
  PYTHONPATH=/app python /app/rag_baseline_v3.py
"""
from __future__ import annotations

import asyncio
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

from app.services import model_gateway, rag_index

CASES = Path("/app/eval-cases-v3-100.jsonl")
OUT = Path("/app/rag-baseline-v3.json")
MODEL = "deepseek-v4.1-flash-1017"
PROVIDER = "bailian"
SYSTEM = ("你是监理资料助手。只能依据给定资料回答；资料不足就说“资料中没有”。"
          "不要编造数字、日期、表号或规则编号。回答末尾列出使用的资料编号。")


def _wilson(k: int, n: int, z: float = 1.96) -> list[float]:
    if not n:
        return [0.0, 0.0]
    p = k / n
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    margin = z * math.sqrt((p * (1 - p) + z * z / (4 * n)) / n) / den
    return [round(max(0.0, centre - margin), 4), round(min(1.0, centre + margin), 4)]


def _check(case: dict, reply: str) -> tuple[bool, dict]:
    expected = case.get("expected") or {}
    checks = {}
    if expected.get("record_type"):
        checks["record_type"] = expected["record_type"] in reply
    if expected.get("form_no"):
        checks["form_no"] = expected["form_no"] in reply
    if expected.get("contains"):
        checks["contains"] = all(word in reply for word in expected["contains"])
    if expected.get("contains_any"):
        checks["contains_any"] = any(word in reply for word in expected["contains_any"])
    if expected.get("must_ask"):
        checks["must_ask"] = any(word in reply for word in expected["must_ask"])
    if expected.get("must_reject"):
        checks["must_reject"] = any(word in reply for word in expected["must_reject"])
    if expected.get("plan_events_min"):
        checks["plan_events_min"] = False
    return bool(checks) and all(checks.values()), checks


async def _answer(case: dict, sem: asyncio.Semaphore) -> dict:
    async with sem:
        chunks = await asyncio.to_thread(rag_index.search, case["input"], top_k=5,
                                         source_types=["knowledge_doc"])
        context = "\n\n".join(
            f"[{index}] {chunk.get('source_name') or chunk.get('source_id')}\n"
            f"{str(chunk.get('content') or '')[:1200]}"
            for index, chunk in enumerate(chunks, 1)
        ) or "（未检索到资料）"
        messages = [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": f"资料：\n{context}\n\n问题：{case['input']}"},
        ]
        text = ""
        try:
            text, _ = await model_gateway.chat_completion(
                messages, temperature=0.0, max_tokens=1200,
                provider=PROVIDER, model=MODEL)
        except Exception as exc:  # noqa: BLE001
            text = f"ERROR {type(exc).__name__}: {exc}"
        ok, checks = _check(case, text)
        return {"case_id": case["case_id"], "layer": case["layer"], "ok": ok,
                "checks": checks, "retrieved": len(chunks),
                "sources": [chunk.get("source_id") for chunk in chunks],
                "reply": text[:2000]}


async def main() -> None:
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--retry", action="store_true")
    args = parser.parse_args()
    cases = [json.loads(line) for line in CASES.read_text(encoding="utf-8").splitlines() if line.strip()]
    if args.retry and OUT.exists():
        existing = json.loads(OUT.read_text(encoding="utf-8"))
        by_id = {item["case_id"]: item for item in existing["results"]}
        for case in cases:
            item = by_id.get(case["case_id"])
            if item and str(item.get("reply") or "").startswith("ERROR"):
                fixed = await _answer(case, asyncio.Semaphore(1))
                by_id[case["case_id"]] = fixed
        results = [by_id[case["case_id"]] for case in cases]
    else:
        sem = asyncio.Semaphore(4)
        results = await asyncio.gather(*[_answer(case, sem) for case in cases])
    layers: dict[str, list[bool]] = defaultdict(list)
    for item in results:
        layers[item["layer"]].append(item["ok"])
    passed = sum(1 for item in results if item["ok"])
    metrics = {
        "n": len(results), "pass": passed,
        "rate": round(passed / len(results), 4) if results else 0,
        "ci95": _wilson(passed, len(results)),
        "by_layer": {key: {"n": len(values), "pass": sum(values),
                           "rate": round(sum(values) / len(values), 4),
                           "ci95": _wilson(sum(values), len(values))}
                     for key, values in layers.items()},
        "retrieval_empty": sum(1 for item in results if item["retrieved"] == 0),
        "errors": sum(1 for item in results if str(item.get("reply") or "").startswith("ERROR")),
    }
    OUT.write_text(json.dumps({"metrics": metrics, "results": results},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(metrics, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
