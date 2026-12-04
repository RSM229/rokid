"""监理 Agent API 冒烟/回归套件。

在服务器本机运行（默认 http://127.0.0.1:6081），输出 Markdown + JSON 报告。
用法：
  INSPECTOR_TOKEN=... python3 agent_api_suite.py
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
REPORT_MD = os.getenv("REPORT_MD", "/tmp/agent_suite_report.md")
REPORT_JSON = os.getenv("REPORT_JSON", "/tmp/agent_suite_report.json")

records: list[dict] = []


def upload_attachment(token: str, conversation_id: str, path: str) -> int:
    boundary = f"----suite{int(time.time() * 1000)}"
    filename = os.path.basename(path)
    body = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"conversation_id\"\r\n\r\n{conversation_id}\r\n"
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
        "Content-Type: application/octet-stream\r\n\r\n"
    ).encode() + open(path, "rb").read() + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(BASE + "/api/media/attachment/upload", data=body, method="POST")
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
    with urllib.request.urlopen(req, timeout=120) as resp:
        return int(json.loads(resp.read().decode()).get("id") or 0)


def call(method: str, path: str, token: str | None = None, body=None, timeout: int = 120):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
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
            return exc.code, {"detail": raw[:500]}
    except Exception as exc:  # noqa: BLE001
        return 0, {"detail": f"{type(exc).__name__}: {exc}"}


def record(case_id: str, name: str, ok: bool, detail: str, evidence=None):
    records.append({
        "id": case_id,
        "name": name,
        "status": "PASS" if ok else "FAIL",
        "detail": detail,
        "evidence": evidence if evidence is not None else "",
        "at": datetime.now().strftime("%H:%M:%S"),
    })
    print(f"[{records[-1]['status']}] {case_id} {name}: {detail}")


def main() -> int:
    if not INSPECTOR_TOKEN:
        print("INSPECTOR_TOKEN 未设置", file=sys.stderr)
        return 2
    print(f"BASE={BASE}")

    status, data = call("POST", "/api/auth/login", body={"username": CHIEF_USER, "password": CHIEF_PASS})
    chief = data.get("access_token", "")
    record("T01", "chief 登录", status == 200 and bool(chief), f"status={status}")

    status, data = call("GET", "/api/agent/review-plans/144", INSPECTOR_TOKEN)
    plan = data.get("plan") or {}
    types = [e.get("record_type") for e in plan.get("events", [])]
    title = (plan.get("events") or [{}])[0].get("title", "")
    record(
        "T02", "plan 144 为材料验收",
        status == 200 and types == ["验收"] and "材料进场验收" in title,
        f"status={status} types={types} title={title[:40]}",
        {"locators": [e.get("locator") for e in plan.get("evidence", [])]},
    )

    status, data = call("GET", "/api/work-record/499", INSPECTOR_TOKEN)
    record("T03", "record 499 类型验收", status == 200 and data.get("record_type") == "验收",
           f"status={status} type={data.get('record_type')} state={data.get('status')}")

    status, data = call("GET", "/api/work-record/499/collaboration-suggestions", INSPECTOR_TOKEN)
    approvers = data.get("approvers") or []
    record("T04", "协作建议按 acceptance 过滤", status == 200 and data.get("required_capability") == "acceptance" and bool(approvers),
           f"status={status} required={data.get('required_capability')} approvers={len(approvers)}")

    created: list[int] = []
    status, data = call("POST", "/api/collaboration", chief, {
        "object_type": "work_record", "object_id": 499, "recipient_id": 39,
        "mode": "action", "action_type": "process", "title": "自动化承接测试",
        "deadline": "2026-12-01",
    })
    item = (data.get("item") or {})
    item_id = int(item.get("id") or 0)
    if item_id:
        created.append(item_id)
    status2, data2 = call("POST", f"/api/collaboration/{item_id}/accept", INSPECTOR_TOKEN, {"detail": "自动化测试"})
    detail_status, detail = call("GET", f"/api/collaboration/{item_id}", INSPECTOR_TOKEN)
    accepted = bool((detail.get("metadata") or {}).get("accepted_at"))
    record("T05", "协作承接", status == 200 and status2 == 200 and accepted,
           f"create={status} accept={status2} accepted={accepted}", (detail.get("metadata") or {}))

    status, data = call("POST", "/api/collaboration", chief, {
        "object_type": "work_record", "object_id": 499, "recipient_id": 39,
        "mode": "action", "action_type": "process", "title": "自动化拒绝测试",
    })
    decline_id = int(((data.get("item") or {}).get("id")) or 0)
    if decline_id:
        created.append(decline_id)
    status2, data2 = call("POST", f"/api/collaboration/{decline_id}/decline", INSPECTOR_TOKEN,
                          {"reason": "自动化测试拒绝"})
    record("T06", "协作拒绝", status == 200 and status2 == 200 and data2.get("status") == "canceled",
           f"create={status} decline={status2} status={data2.get('status')}")

    status, data = call("POST", "/api/collaboration", chief, {
        "object_type": "work_record", "object_id": 499, "recipient_id": 39,
        "mode": "action", "action_type": "process", "title": "自动化逾期升级",
        "deadline": "2026-12-01",
    })
    escalate_id = int(((data.get("item") or {}).get("id")) or 0)
    if escalate_id:
        created.append(escalate_id)
    status2, data2 = call("POST", f"/api/collaboration/{escalate_id}/escalate", INSPECTOR_TOKEN,
                          {"reason": "自动化测试升级"})
    status3, overdue = call("GET", "/api/collaboration/overdue", chief)
    record("T07", "逾期列表 + 升级", status == 200 and status2 == 200 and status3 == 200 and overdue.get("count", 0) >= 1,
           f"escalate={status2} overdue={overdue.get('count')}")

    status, data = call("POST", "/api/work-record/499/rectification", INSPECTOR_TOKEN,
                        {"requirement": "自动化测试整改", "assignee_id": 39, "deadline": "2026-12-08"})
    rect_status = (data.get("rectification") or {}).get("status")
    status2, data2 = call("POST", "/api/work-record/499/rectification/respond", INSPECTOR_TOKEN,
                          {"note": "自动化测试回复", "image_urls": []})
    respond_status = (data2.get("rectification") or {}).get("status")
    status3, data3 = call("POST", "/api/work-record/499/rectification/verify", chief,
                          {"result": "合格", "note": "自动化测试复查"})
    verify_status = (data3.get("rectification") or {}).get("status")
    record("T08", "整改闭环", status == 200 and rect_status == "待整改" and status2 == 200
           and respond_status == "待复查" and status3 == 200 and verify_status == "已闭环",
           f"start={rect_status} respond={respond_status} verify={verify_status}")

    status, data = call("POST", "/api/work-record/499/submit", INSPECTOR_TOKEN, {})
    submitted = data.get("status")
    status2, data2 = call("POST", "/api/work-record/499/approve", chief, {})
    approve_detail = str(data2.get("detail") or "")
    status3, data3 = call("POST", "/api/work-record/499/reject", chief, {"reason": "自动化测试清理"})
    record("T09", "提交→指派审批→质量拦截→驳回",
           status == 200 and submitted == "已提交" and status2 == 400 and "补全" in approve_detail
           and status3 == 200,
           f"submit={submitted} approve={status2}:{approve_detail[:20]} reject={status3}")

    status, data = call("POST", "/api/agent/runtime/chat", chief, {
        "message": "我上传了附件，请先看看里面有什么。",
        "conversation_id": "1760000000999", "attachment_ids": [12], "mode": "web",
    }, timeout=420)
    reply = str(data.get("reply") or "")
    record("T10", "runtime 单附件读图", status == 200 and len(reply) > 50
           and "读不到" not in reply and "不在当前会话" not in reply,
           f"status={status} kind={data.get('kind')} len={len(reply)}", reply[:200])

    nn_conv = f"suite-nn-{int(time.time())}"
    try:
        nn_ids = [
            upload_attachment(INSPECTOR_TOKEN, nn_conv, os.getenv("NN_IMAGE_A", "/tmp/realmat/p1.jpg")),
            upload_attachment(INSPECTOR_TOKEN, nn_conv, os.getenv("NN_IMAGE_B", "/tmp/realmat/p2.jpg")),
        ]
    except Exception as exc:  # noqa: BLE001
        nn_ids = []
        print(f"T11 附件播种失败: {type(exc).__name__}: {exc}")
    status, data = call("POST", "/api/agent/runtime/chat", INSPECTOR_TOKEN, {
        "message": "这两张是沙盛四路 2026-11-01 的现场照片，巡视人张三，巡视时间 09:00-10:00。"
                   "请整理成一条巡视记录，并说明来源。",
        "conversation_id": nn_conv, "attachment_ids": nn_ids, "mode": "web",
    }, timeout=480)
    plan2 = ((data.get("review_plan") or {}).get("plan") or {})
    evidence = plan2.get("evidence") or []
    types2 = [e.get("record_type") for e in plan2.get("events", [])]
    locators = [e.get("locator") for e in evidence]
    record("T11", "runtime N:N 提案带来源",
           status == 200 and data.get("kind") == "action" and len(evidence) >= 2 and bool(types2),
           f"status={status} kind={data.get('kind')} evidence={len(evidence)} types={types2}",
           {"locators": locators, "attachments": nn_ids})

    status, data = call("POST", "/api/agent/runtime/chat", chief, {
        "message": "请把这两个附件整理成一条巡视记录。",
        "conversation_id": nn_conv, "attachment_ids": nn_ids, "mode": "web",
    }, timeout=480)
    reply12 = str(data.get("reply") or "")
    plan12 = ((data.get("review_plan") or {}).get("plan") or {})
    record("T12", "跨用户附件隔离",
           status == 200 and not plan12.get("evidence")
           and ("不在当前会话" in reply12 or "读不到" in reply12 or "没有附件" in reply12),
           f"status={status} kind={data.get('kind')} evidence={len(plan12.get('evidence') or [])}",
           reply12[:200])

    field_conv = f"suite-field-{int(time.time())}"
    status, data = call("POST", "/api/agent/runtime/chat", INSPECTOR_TOKEN, {
        "message": "2026-12-04 沙盛四路等四条道路工程污水管道材料进场验收。"
                   "验收单位：中铁十二局；参验人员：张三、李四；验收结论：合格；"
                   "验收依据：GB50268-2008；施工单位自检结论：合格；现场照片：已拍摄存档；"
                   "管材规格 DRCP-Ⅲ 1000*2000mm。请整理成验收记录。",
        "conversation_id": field_conv, "mode": "web",
    }, timeout=480)
    rp_field = data.get("review_plan") or {}
    plan_field = rp_field.get("plan") or {}
    flat_fields = {}
    for event in plan_field.get("events", []):
        for _form, values in (event.get("fields") or {}).items():
            if isinstance(values, dict):
                flat_fields.update(values)
    field_ok = (
        status == 200 and data.get("kind") == "action"
        and bool(flat_fields.get("acceptance_participants"))
        and bool(flat_fields.get("supervision_conclusion"))
    )
    field_detail = f"status={status} kind={data.get('kind')} fields={len(flat_fields)}"
    field_record = 0
    if field_ok:
        plan_id = int(rp_field.get("id") or 0)
        revision = int(rp_field.get("revision") or 0)
        confirm_status, _ = call("POST", f"/api/agent/review-plans/{plan_id}/confirm",
                                 INSPECTOR_TOKEN, {"revision": revision})
        exec_status, executed = call("POST", f"/api/agent/review-plans/{plan_id}/execute",
                                     INSPECTOR_TOKEN, {
                                         "revision": revision,
                                         "request_id": f"suite-field-{plan_id}",
                                         "execution_id": f"suite-field:{plan_id}:{revision}",
                                     })
        rows = (executed.get("execution_result") or {}).get("records") or []
        field_record = int(rows[0]["record_id"]) if rows else 0
        if field_record:
            rec_status, rec = call("GET", f"/api/work-record/{field_record}", INSPECTOR_TOKEN)
            field_ok = (
                confirm_status == 200 and exec_status == 200
                and rec.get("acceptance_result") == "合格"
                and bool(rec.get("acceptance_participants"))
            )
            field_detail += f" record={field_record} acceptance_result={rec.get('acceptance_result')}"
    record("T13", "Agent 按模板填满验收字段", field_ok, field_detail,
           {"fields": flat_fields, "record_id": field_record})

    for cid in created:
        call("POST", f"/api/collaboration/{cid}/cancel", chief, {"reason": "自动化测试清理"})

    passed = sum(1 for r in records if r["status"] == "PASS")
    failed = [r for r in records if r["status"] == "FAIL"]
    summary = f"{passed}/{len(records)} passed"
    md = [
        "# 监理 Agent API 冒烟/回归测试记录",
        "",
        f"- 时间：{datetime.now().isoformat(timespec='seconds')}",
        f"- 环境：{BASE}",
        f"- 结果：{summary}",
        "",
        "| 用例 | 名称 | 结果 | 证据 |",
        "|---|---|---|---|",
    ]
    for r in records:
        evidence_text = json.dumps(r["evidence"], ensure_ascii=False) if not isinstance(r["evidence"], str) else r["evidence"]
        evidence_text = evidence_text.replace("|", "\\|").replace("\n", " ")
        md.append(f"| {r['id']} | {r['name']} | {r['status']} | {r['detail']} {evidence_text[:300]} |")
    md.append("")
    md.append("## 失败项")
    md.append("")
    md.extend([f"- {r['id']} {r['name']}: {r['detail']}" for r in failed] or ["- 无"])
    with open(REPORT_MD, "w", encoding="utf-8") as fh:
        fh.write("\n".join(md))
    with open(REPORT_JSON, "w", encoding="utf-8") as fh:
        json.dump({"summary": summary, "records": records}, fh, ensure_ascii=False, indent=2)
    print(f"REPORT={REPORT_MD} SUMMARY={summary}")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
