"""v3 P0 smoke runner：20 条分层用例，只测不改。

用法：
  python scripts/eval_v3_runner.py --out docs/eval-smoke-v3.json
环境：
  EVAL_BASE (默认 http://127.0.0.1:6081)
  EVAL_USER / EVAL_PASSWORD (默认 chief / admin123)
  EVAL_MODEL / EVAL_PROVIDER (默认 deepseek-v4.1-flash-1017 / bailian)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import time
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

BASE = "http://127.0.0.1:6081"
USER = "chief"
PASSWORD = "admin123"
MODEL = "deepseek-v4.1-flash-1017"
PROVIDER = "bailian"


def _post(path: str, payload: dict, token: str | None = None) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode()
    req = urllib.request.Request(BASE + path, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=300) as resp:
        return json.loads(resp.read().decode())


def login() -> str:
    return _post("/api/auth/login", {"username": USER, "password": PASSWORD})["access_token"]


def check(case: dict, response: dict) -> tuple[bool, dict]:
    expected = case.get("expected") or {}
    reply = str(response.get("reply") or "")
    plan = (response.get("review_plan") or {}).get("plan") or {}
    events = plan.get("events") or []
    types = [str(event.get("record_type") or "") for event in events]
    checks: dict[str, bool] = {}

    if expected.get("record_type"):
        checks["record_type"] = expected["record_type"] in types or expected["record_type"] in reply
    if expected.get("record_type_any"):
        checks["record_type_any"] = any(value in types or value in reply
                                        for value in expected["record_type_any"])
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
        checks["plan_events_min"] = len(events) >= int(expected["plan_events_min"])

    return all(checks.values()) and bool(checks), {
        "checks": checks,
        "reply_head": reply[:200],
        "plan_events": len(events),
        "record_types": types,
        "citation_status": (response.get("citation_status") or {}).get("status"),
        "claim_status": (response.get("claim_status") or {}).get("status"),
    }


def _wilson(passed: int, total: int, z: float = 1.96) -> list[float]:
    if total <= 0:
        return [0.0, 0.0]
    p = passed / total
    denom = 1 + z * z / total
    centre = (p + z * z / (2 * total)) / denom
    margin = z * math.sqrt((p * (1 - p) + z * z / (4 * total)) / total) / denom
    return [round(max(0.0, centre - margin), 4), round(min(1.0, centre + margin), 4)]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", default="docs/eval-cases-v3-smoke.jsonl")
    parser.add_argument("--out", default="docs/eval-smoke-v3.json")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--only", default="")
    parser.add_argument("--manifest", default="")
    args = parser.parse_args()

    global BASE, USER, PASSWORD, MODEL, PROVIDER
    import os

    BASE = os.environ.get("EVAL_BASE", BASE)
    USER = os.environ.get("EVAL_USER", USER)
    PASSWORD = os.environ.get("EVAL_PASSWORD", PASSWORD)
    MODEL = os.environ.get("EVAL_MODEL", MODEL)
    PROVIDER = os.environ.get("EVAL_PROVIDER", PROVIDER)

    cases = [json.loads(line) for line in Path(args.cases).read_text(encoding="utf-8").splitlines() if line.strip()]
    frozen_hash = None
    if args.manifest:
        manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
        payload = "\n".join(json.dumps(case, ensure_ascii=False) for case in cases) + "\n"
        frozen_hash = hashlib.sha256(payload.encode()).hexdigest()[:16]
        if frozen_hash != manifest.get("frozen_hash"):
            print(json.dumps({"status": "hash_mismatch", "actual": frozen_hash,
                              "expected": manifest.get("frozen_hash")}, ensure_ascii=False))
            return 2
    if args.only:
        wanted = {item.strip() for item in args.only.split(",") if item.strip()}
        cases = [case for case in cases if case["case_id"] in wanted]
    if args.limit:
        cases = cases[:args.limit]
    token = login()
    results = []
    for index, case in enumerate(cases):
        started = time.time()
        payload = {
            "message": case["input"],
            "request_id": f"eval-{case['case_id']}-{int(time.time())}",
            "conversation_id": f"eval-{case['case_id']}-{int(time.time())}",
            "model": MODEL,
            "provider": PROVIDER,
        }
        try:
            response = _post("/api/agent/runtime/chat", payload, token)
            ok, detail = check(case, response)
            error = ""
        except Exception as exc:  # noqa: BLE001
            ok, detail, error = False, {}, f"{type(exc).__name__}: {exc}"
        latency_ms = round((time.time() - started) * 1000)
        results.append({
            "case_id": case["case_id"], "layer": case["layer"], "ok": ok,
            "latency_ms": latency_ms, "error": error,
            "reply": str(response.get("reply") or "")[:4000] if not error else "",
            **detail,
        })
        print(json.dumps({"i": index + 1, "id": case["case_id"], "ok": ok, "ms": latency_ms},
                         ensure_ascii=False))

    layers: dict[str, list[bool]] = defaultdict(list)
    for item in results:
        layers[item["layer"]].append(item["ok"])
    metrics = {
        "n": len(results),
        "pass": sum(1 for item in results if item["ok"]),
        "pass_rate": round(sum(1 for item in results if item["ok"]) / len(results), 4) if results else 0.0,
        "pass_ci95": _wilson(sum(1 for item in results if item["ok"]), len(results)),
        "by_layer": {layer: {"n": len(values), "pass": sum(values),
                             "rate": round(sum(values) / len(values), 4),
                             "ci95": _wilson(sum(values), len(values))}
                     for layer, values in layers.items()},
        "citation_status": dict(Counter(item.get("citation_status") for item in results)),
        "claim_status": dict(Counter(item.get("claim_status") for item in results)),
        "claim_status": dict(Counter(item.get("claim_status") for item in results)),
        "errors": sum(1 for item in results if item["error"]),
        "p50_latency_ms": sorted(item["latency_ms"] for item in results)[len(results) // 2] if results else 0,
    }
    report = {
        "status": "smoke_only_inconclusive",
        "reason": "no RAG baseline; synthetic/unreviewed cases" if len(results) == 100 else "smoke subset",
        "frozen_hash": frozen_hash,
        "metrics": metrics,
        "results": results,
    }
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(metrics, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
