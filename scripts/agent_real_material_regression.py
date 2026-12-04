"""真实素材回归套件（可重复）。

用法：
  MATERIALS=/path/to/素材 BASE=http://127.0.0.1:6081 TOKEN=... \
    python3 scripts/agent_real_material_regression.py

当前覆盖两个稳定场景：
1) DOCX 口语长句 + 排除条件：只建沙盛四路 1 条巡视，日期/巡视人/时间正确，证据指向 DOCX。
2) 照片-only + “看看这些”：不生成记录，先追问要做什么。
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = os.getenv("BASE", "http://127.0.0.1:6081")
TOKEN = os.getenv("TOKEN", "")
MATERIALS = Path(os.getenv("MATERIALS", ""))
REPORT_DIR = Path(os.getenv("REPORT_DIR", "docs"))


def upload(path: Path, conversation_id: str) -> int:
    boundary = f"----rm{int(time.time() * 1000)}"
    body = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"conversation_id\"\r\n\r\n{conversation_id}\r\n"
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{path.name}\"\r\n"
        "Content-Type: application/octet-stream\r\n\r\n"
    ).encode() + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    request = urllib.request.Request(BASE + "/api/media/attachment/upload", data=body, method="POST")
    request.add_header("Authorization", f"Bearer {TOKEN}")
    request.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
    with urllib.request.urlopen(request, timeout=300) as response:
        return int(json.loads(response.read().decode())["id"])


def chat(conversation_id: str, message: str, attachment_ids: list[int]) -> dict:
    payload = {
        "message": message, "conversation_id": conversation_id,
        "attachment_ids": attachment_ids, "model": "deepseek-v4.1-flash-1017",
        "provider": "bailian", "mode": "web",
    }
    request = urllib.request.Request(
        BASE + "/api/agent/runtime/chat",
        data=json.dumps(payload, ensure_ascii=False).encode(), method="POST",
    )
    request.add_header("Authorization", f"Bearer {TOKEN}")
    request.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(request, timeout=600) as response:
        return json.loads(response.read().decode())


def case_docx_colloquial() -> dict:
    path = MATERIALS / "r1129.docx"
    conversation = f"real-docx-{int(time.time())}"
    attachment_id = upload(path, conversation)
    data = chat(conversation, (
        "把11月29号日报里头的沙盛四路那段整理成巡视记录，大兴路和建材纵一路先不要；"
        "巡视人张三，时间大概九点到十一点，日期就按29号。"
    ), [attachment_id])
    plan = (data.get("review_plan") or {}).get("plan") or {}
    events = plan.get("events") or []
    errors = []
    if data.get("kind") != "action":
        errors.append(f"kind={data.get('kind')}")
    if len(events) != 1:
        errors.append(f"events={len(events)}")
    event = events[0] if events else {}
    if "沙盛" not in str(event.get("section") or ""):
        errors.append("section 不是沙盛")
    if str(event.get("date")) != "2026-11-29":
        errors.append(f"date={event.get('date')}")
    fields = (event.get("fields") or {}).get("shijian_11_xunshi") or {}
    if fields.get("inspector") != "张三":
        errors.append("inspector 不是张三")
    if not str(fields.get("start_time") or "").endswith("09:00"):
        errors.append("start_time 不是09:00")
    if event.get("evidence_ids") is None:
        errors.append("没有证据")
    return {
        "case": "docx_colloquial", "pass": not errors, "errors": errors,
        "plan": (data.get("review_plan") or {}).get("id"), "events": len(events),
    }


def case_photos_only() -> dict:
    conversation = f"real-photos-{int(time.time())}"
    ids = [upload(MATERIALS / "p1.jpg", conversation), upload(MATERIALS / "p2.jpg", conversation)]
    data = chat(conversation, "看看这些", ids)
    plan = data.get("review_plan")
    errors = []
    if data.get("kind") != "chat":
        errors.append(f"kind={data.get('kind')}")
    if plan:
        errors.append("不应生成记录计划")
    if not data.get("reply"):
        errors.append("没有回复")
    return {"case": "photos_only", "pass": not errors, "errors": errors,
            "kind": data.get("kind"), "reply": str(data.get("reply") or "")[:160]}


def main() -> int:
    if not TOKEN or not MATERIALS.is_dir():
        print("需要 TOKEN 和 MATERIALS 目录")
        return 2
    results = [case_docx_colloquial(), case_photos_only()]
    passed = sum(1 for item in results if item["pass"])
    report = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "passed": passed,
              "total": len(results), "results": results}
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    (REPORT_DIR / "agent-real-material-regression.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (REPORT_DIR / "agent-real-material-regression.md").write_text(
        "# 真实素材回归\n\n" + "\n".join(
            f"- {'PASS' if item['pass'] else 'FAIL'} {item['case']}: {item.get('errors')}"
            for item in results
        ) + f"\n\n合计：{passed}/{len(results)}\n",
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
