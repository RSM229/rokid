"""四类监理记录端到端回归：runtime → 记录 → 文书 → 签认 → 提交/审批/归档。

服务器本机运行：
  INSPECTOR_TOKEN=... CHIEF_USER=chief CHIEF_PASS=admin123 python3 records_e2e_suite.py
输出 /tmp/records_e2e_report.md / .json
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime

BASE = os.getenv("BASE", "http://127.0.0.1:6081")
CHIEF_USER = os.getenv("CHIEF_USER", "chief")
CHIEF_PASS = os.getenv("CHIEF_PASS", "admin123")
INSPECTOR_TOKEN = os.getenv("INSPECTOR_TOKEN", "")
REPORT_MD = os.getenv("REPORT_MD", "/tmp/records_e2e_report.md")
REPORT_JSON = os.getenv("REPORT_JSON", "/tmp/records_e2e_report.json")

PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010804000000"
    "b51c0c020000000b49444154789c6364f80f0001050101c638d98c0000000049454e44ae426082"
)

records: list[dict] = []


def call(method: str, path: str, token: str | None = None, body=None, timeout: int = 120):
    data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    if body is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"detail": raw[:400]}
    except Exception as exc:  # noqa: BLE001
        return 0, {"detail": f"{type(exc).__name__}: {exc}"}


def upload_attachment(token: str, conversation: str) -> int:
    boundary = f"----e2e{int(time.time() * 1000)}"
    parts = [
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"conversation_id\"\r\n\r\n{conversation}\r\n".encode(),
        (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
            f"filename=\"e2e.png\"\r\nContent-Type: image/png\r\n\r\n"
        ).encode(),
        PNG,
        f"\r\n--{boundary}--\r\n".encode(),
    ]
    req = urllib.request.Request(BASE + "/api/media/attachment/upload", data=b"".join(parts), method="POST")
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
    with urllib.request.urlopen(req, timeout=120) as resp:
        return int(json.loads(resp.read().decode()).get("id") or 0)


CASES = [
    {
        "name": "验收（带照片）",
        "kind": "验收",
        "attachment": True,
        "message": (
            "2026-12-04 沙盛四路等四条道路工程污水管道材料进场验收。"
            "验收单位：中铁十二局；参验人员：张三、李四；验收结论：合格；"
            "验收依据：GB50268-2008；施工单位自检结论：合格；"
            "管材规格 DRCP-Ⅲ 1000*2000mm。现场举牌验收照片见附件。"
            "请整理成验收记录并关联照片来源。"
        ),
    },
    {
        "name": "旁站（市政）",
        "kind": "旁站",
        "attachment": False,
        "message": (
            "2026-12-04 沙盛四路等四条道路工程，西楼十一层A区混凝土浇筑旁站。"
            "旁站开始时间 2026-12-04 20:00，结束 22:30；施工单位中铁十二局；"
            "现场作业人员 8 人；材料：C30混凝土，坍落度180mm；"
            "质检员、安全员、施工员均到场；监理情况：施工单位质检员、安全员、施工员均到岗，"
            "混凝土浇筑过程正常；旁站内容：混凝土浇筑及振捣，无异常。请整理成旁站记录。"
        ),
    },
    {
        "name": "巡视（市政）",
        "kind": "巡视",
        "attachment": False,
        "message": (
            "2026-12-04 沙盛四路等四条道路工程，污水管道施工区域 ss-W44 巡视。"
            "巡视人：张三；巡视开始时间 09:00；现场检查管沟支护、临边防护、材料堆放，"
            "未发现异常。请整理成巡视记录。"
        ),
    },
    {
        "name": "见证",
        "kind": "见证",
        "attachment": False,
        "message": (
            "2026-12-04 沙盛四路等四条道路工程，见证取样：钢筋混凝土排水管 "
            "DRCP-Ⅲ 1000*2000mm，取样数量 3 组，计量单位 组，使用部位污水管道 ss-W44，"
            "取样日期 2026-12-04，取样人 张三，见证结论 合格。请整理成见证记录。"
        ),
    },
]


def run_case(case: dict, chief: str) -> None:
    cid = f"e2e-{case['kind']}-{int(time.time())}"
    note = {"conversation": cid, "kind": case["kind"]}
    try:
        body = {"message": case["message"], "conversation_id": cid, "mode": "web"}
        if case["attachment"]:
            attachment_id = upload_attachment(INSPECTOR_TOKEN, cid)
            body["attachment_ids"] = [attachment_id]
            note["attachment_id"] = attachment_id
        status, data = call("POST", "/api/agent/runtime/chat", INSPECTOR_TOKEN, body, timeout=480)
        note["runtime"] = {"status": status, "kind": data.get("kind")}
        rp = data.get("review_plan") or {}
        if status != 200 or data.get("kind") != "action" or not rp.get("id"):
            records.append({"name": case["name"], "status": "FAIL", "stage": "runtime",
                            "detail": str(data.get("reply") or "")[:300], **note})
            return
        plan_id, revision = int(rp["id"]), int(rp.get("revision") or 0)
        confirm_status, _ = call("POST", f"/api/agent/review-plans/{plan_id}/confirm",
                                 INSPECTOR_TOKEN, {"revision": revision})
        exec_status, executed = call("POST", f"/api/agent/review-plans/{plan_id}/execute",
                                     INSPECTOR_TOKEN, {
                                         "revision": revision,
                                         "request_id": f"e2e-{plan_id}",
                                         "execution_id": f"e2e:{plan_id}:{revision}",
                                     })
        rows = (executed.get("execution_result") or {}).get("records") or []
        if confirm_status != 200 or exec_status != 200 or not rows:
            records.append({"name": case["name"], "status": "FAIL", "stage": "execute",
                            "detail": f"confirm={confirm_status} execute={exec_status}", **note})
            return
        record_id = int(rows[0]["record_id"])
        note["record_id"] = record_id
        doc_status, doc = call("POST", "/api/form-docs/generate", chief, {"record_id": record_id}, timeout=180)
        doc_id = int(doc.get("doc_id") or 0)
        note["doc"] = {"status": doc_status, "doc_id": doc_id,
                       "form_code": doc.get("form_code"), "detail": doc.get("detail")}
        if doc_status != 200 or not doc_id:
            records.append({"name": case["name"], "status": "FAIL", "stage": "document",
                            "detail": str(doc.get("detail") or "")[:300], **note})
            return
        signoff_status, signoffs = call("GET", f"/api/documents/{doc_id}/signoffs", chief)
        slots = [s for s in (signoffs.get("slots") or []) if s.get("required") and not s.get("completed")]
        signed = []
        for slot in slots:
            mode_status, _ = call("POST", f"/api/documents/{doc_id}/signing-mode", chief,
                                  {"slot": slot["key"], "mode": "offline"})
            sign_status, sign_data = call("POST", f"/api/documents/{doc_id}/offline-signoff", chief,
                                          {"slot": slot["key"]})
            signed.append({"slot": slot["key"], "mode": mode_status, "sign": sign_status,
                           "detail": sign_data.get("detail")})
            if mode_status != 200 or sign_status != 200:
                records.append({"name": case["name"], "status": "FAIL", "stage": "signoff",
                                "detail": json.dumps(signed, ensure_ascii=False)[:400], **note})
                return
        submit_status, submit = call("POST", f"/api/work-record/{record_id}/submit", chief, {})
        approve_status, approve = call("POST", f"/api/work-record/{record_id}/approve", chief, {})
        archive_status, archive = call("POST", f"/api/work-record/{record_id}/archive", chief, {})
        note["lifecycle"] = {"submit": submit_status, "approve": approve_status, "archive": archive_status}
        ok = (submit_status == 200 and approve_status == 200 and archive_status == 200)
        records.append({
            "name": case["name"], "status": "PASS" if ok else "FAIL",
            "stage": "lifecycle" if not ok else "done",
            "detail": f"doc={doc_id} submit={submit_status} approve={approve_status} archive={archive_status}",
            "slots": signed, **note,
        })
    except Exception as exc:  # noqa: BLE001
        records.append({"name": case["name"], "status": "FAIL", "stage": "exception",
                        "detail": f"{type(exc).__name__}: {exc}", **note})


def main() -> int:
    if not INSPECTOR_TOKEN:
        print("INSPECTOR_TOKEN missing", file=sys.stderr)
        return 2
    status, data = call("POST", "/api/auth/login", body={"username": CHIEF_USER, "password": CHIEF_PASS})
    chief = data.get("access_token", "")
    if status != 200 or not chief:
        print("chief login failed", status)
        return 2
    for case in CASES:
        print(f"--- {case['name']} ---")
        run_case(case, chief)
        print(json.dumps(records[-1], ensure_ascii=False)[:500])
    passed = sum(1 for r in records if r["status"] == "PASS")
    md = [
        "# 四类记录端到端回归记录",
        "",
        f"- 时间：{datetime.now().isoformat(timespec='seconds')}",
        f"- 环境：{BASE}",
        f"- 结果：{passed}/{len(records)} passed",
        "",
        "| 类型 | 结果 | 阶段 | 证据 |",
        "|---|---|---|---|",
    ]
    for r in records:
        detail = str(r.get("detail") or "").replace("|", "\\|")
        md.append(f"| {r['name']} | {r['status']} | {r.get('stage','')} | {detail[:260]} |")
    with open(REPORT_MD, "w", encoding="utf-8") as fh:
        fh.write("\n".join(md))
    with open(REPORT_JSON, "w", encoding="utf-8") as fh:
        json.dump({"summary": f"{passed}/{len(records)}", "records": records}, fh, ensure_ascii=False, indent=2)
    print(f"REPORT={REPORT_MD} SUMMARY={passed}/{len(records)}")
    return 0 if passed == len(records) else 1


if __name__ == "__main__":
    raise SystemExit(main())
