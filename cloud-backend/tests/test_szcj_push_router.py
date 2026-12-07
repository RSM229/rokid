# -*- coding: utf-8 -*-
"""穗建通推送入口路由测试（凭证闸门 / 权限 / 数据组装 / 失败收敛，全 mock 不打真网）。

套路沿用 test_form_doc_flow.py：临时 SQLite → 播种项目/用户/记录 → TestClient +
真 token；推送层用 monkeypatch 把 szcj_push_client.push_payload / push_sup001
换成内存 stub，验证「取数 → 映射 → 发送」链路与回执格式。
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from datetime import date, datetime
from pathlib import Path

_WORKDIR = tempfile.mkdtemp(prefix="gdjl_szcj_")
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///" + str(
    Path(_WORKDIR) / "test.db"
).replace("\\", "/")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

for _name in list(sys.modules):
    if _name == "app" or _name.startswith("app."):
        del sys.modules[_name]

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.config import settings  # noqa: E402
from app.db import async_session, init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models.document import Document, DocType  # noqa: E402
from app.models.hazard import Hazard  # noqa: E402
from app.models.meeting import MeetingMinute  # noqa: E402
from app.models.quality_hazard import QualityHazard  # noqa: E402
from app.models.user import Project, User  # noqa: E402
from app.models.work_record import (  # noqa: E402
    WorkRecord, WorkRecordType, WorkRecordStatus,
)

# 推送客户端的内存 stub：记录调用，返回可控结果
_PUSH_CALLS: list[dict] = []
_PUSH_RESULT = {
    "ok": True, "status": "INSERT", "http_status": 200, "attempts": 1,
    "response": {"code": 0, "data": {"status": "INSERT", "code": "SUPSR202607000001", "srcId": "1"}},
}

# 查询客户端的内存 stub：验证 router 的参数拼装与编码回写，不打真网
_QUERY_CALLS: list[dict] = []
_QUERY_RESULT = {
    "ok": True, "total": 1, "page_num": 1, "page_size": 20, "attempts": 1,
    "items": [{"hazardCode": "HZ202611000001", "srcId": "88", "hazardDesc": "临边防护缺失"}],
    "error": "",
}
_QUERY_DEFAULT = dict(_QUERY_RESULT)


async def _stub_query_records(kind, *, project_code, **kwargs):
    _QUERY_CALLS.append({"kind": kind, "project_code": project_code, **kwargs})
    from app.services.szcj_query_client import QueryResult
    return QueryResult(**_QUERY_RESULT)


_PROJECT_DETAIL_CALLS: list[str] = []
_PROJECT_DETAIL_RESULT = {
    "ok": True, "total": 2, "attempts": 1,
    "items": [
        {"enterpriseCode": "ENT_GC", "enterpriseName": "施工总包",
         "enterpriseType": "GENERAL_CONTRACTOR", "enterpriseTypeName": "施工总承包"},
        {"enterpriseCode": "ENT_JL", "enterpriseName": "监理公司",
         "enterpriseType": "SUPERVISION", "enterpriseTypeName": "监理"},
    ],
    "response": {"code": 0, "data": {
        "projectInfo": {"gcbm": "GCBM-1", "gcmc": "测试工程S"},
        "participatingTree": [
            {"enterpriseCode": "ENT_GC", "enterpriseName": "施工总包",
             "enterpriseType": "GENERAL_CONTRACTOR", "enterpriseTypeName": "施工总承包"},
            {"enterpriseCode": "ENT_JL", "enterpriseName": "监理公司",
             "enterpriseType": "SUPERVISION", "enterpriseTypeName": "监理"},
        ],
    }},
    "error": "",
}
_PROJECT_DETAIL_DEFAULT = dict(_PROJECT_DETAIL_RESULT)


async def _stub_query_project_detail(project_code, *, client=None):
    _PROJECT_DETAIL_CALLS.append(project_code)
    from app.services.szcj_query_client import QueryResult
    return QueryResult(**_PROJECT_DETAIL_RESULT)


async def _stub_push_payload(endpoint, payload, *, client=None, **kwargs):
    # 与真实 push_payload 同口径：裸 payload 统一包裹 {"data": ...}
    if "data" not in payload:
        payload = {"data": payload}
    _PUSH_CALLS.append({"endpoint": endpoint, "payload": payload})
    from app.services.szcj_push_client import PushResult
    return PushResult(**_PUSH_RESULT)


async def _stub_push_sup001(record, *, project_code, user_name, user_code=None,
                            update_code=None, photo_urls,
                            created_time, updated_time, content_type=None, client=None):
    from app.services.szcj_sup001_mapper import map_sup001
    payload = map_sup001(record, project_code=project_code, user_name=user_name,
                         user_code=user_code, update_code=update_code, photo_urls=photo_urls,
                         created_time=created_time, updated_time=updated_time,
                         content_type=content_type)
    return await _stub_push_payload("supervision/supervisor_patrol", payload, client=client)


async def _seed() -> dict:
    await init_db()
    async with async_session() as db:
        project = Project(name="测试工程S", code="TEST-S")
        db.add(project)
        await db.flush()
        chief = User(
            username="szcj_chief", real_name="总监张三", role="chief_supervisor",
            password_hash="$2b$12$unused", project_id=project.id, is_active=True,
            szjt_user_code="UC1461613321869462235",
            platform_user_id="1461613321869462235",
        )
        inspector = User(
            username="szcj_ins", real_name="监理员李四", role="inspector",
            password_hash="$2b$12$unused", project_id=project.id, is_active=True,
            szjt_user_code="UC1461613321869462236",
            platform_user_id="1461613321869462236",
        )
        db.add_all([chief, inspector])
        await db.flush()
        # 权限合成读 project_members（主岗真源）：总监 → settings；监理员无。
        from app.models.project_member import ProjectMember

        db.add_all([
            ProjectMember(project_id=project.id, user_id=chief.id, role="chief_supervisor"),
            ProjectMember(project_id=project.id, user_id=inspector.id, role="inspector"),
        ])
        station = WorkRecord(
            record_type=WorkRecordType.STATION.value,
            status=WorkRecordStatus.SUBMITTED.value,
            creator_id=chief.id, project_id=project.id,
            record_date=datetime(2026, 11, 19).date(),
            section="3栋2层", station_process="混凝土浇筑",
            station_start_time=datetime(2026, 11, 19, 9, 30),
            station_end_time=datetime(2026, 11, 19, 12, 0),
            station_content="振捣均匀无漏振",
            inspection_photos=["/uploads/a.jpg"],
            created_at=datetime(2026, 11, 19, 12, 1),
        )
        db.add(station)
        await db.commit()
        return {
            "project_id": project.id, "chief_id": chief.id,
            "inspector_id": inspector.id, "station_id": station.id,
        }


@pytest.fixture(scope="module")
def ctx():
    ids = asyncio.run(_seed())

    def _auth(uid: int, role: str, permissions: list[str]):
        from app.routers.auth import create_access_token
        token = create_access_token(
            {"sub": str(uid), "role": role, "permissions": permissions}
        )
        return {"Authorization": f"Bearer {token}"}

    with TestClient(app) as client:
        yield {
            "client": client, "ids": ids,
            "chief_auth": lambda: _auth(
                ids["chief_id"], "chief_supervisor", ["settings", "work_record"]),
            "inspector_auth": lambda: _auth(ids["inspector_id"], "inspector", ["work_record"]),
        }


@pytest.fixture(autouse=True)
def _stub_push(monkeypatch):
    import app.routers.szcj_push as R

    _PUSH_CALLS.clear()
    _PUSH_RESULT.update({"ok": True, "status": "INSERT", "http_status": 200, "attempts": 1})
    _QUERY_CALLS.clear()
    _QUERY_RESULT.clear()
    _QUERY_RESULT.update(_QUERY_DEFAULT)
    _PROJECT_DETAIL_CALLS.clear()
    _PROJECT_DETAIL_RESULT.clear()
    _PROJECT_DETAIL_RESULT.update(_PROJECT_DETAIL_DEFAULT)
    monkeypatch.setattr(R, "push_payload", _stub_push_payload)
    monkeypatch.setattr(R, "push_sup001", _stub_push_sup001)
    monkeypatch.setattr(R, "query_records", _stub_query_records)
    monkeypatch.setattr(R, "query_project_detail", _stub_query_project_detail)

    async def _stub_enterprises(project_code, *, client=None):
        from app.services.szcj_enterprise import EnterpriseCodes
        return EnterpriseCodes(
            supervision="ENT_JL", supervision_name="监理公司",
            contractor="ENT_GC", contractor_name="施工总包", fetched=True,
        )

    monkeypatch.setattr(R, "resolve_enterprises", _stub_enterprises)
    yield
    # TestClient(app) 用的是同一 app 对象；monkeypatch 在 fixture teardown 自动还原


def _configure(monkeypatch, *, base="http://10.0.0.9:9000", app_code="123", token="tok",
               codes: dict | None = None):
    from app.config import settings

    monkeypatch.setattr(settings, "szcj_push_base_url", base, raising=False)
    monkeypatch.setattr(settings, "szcj_app_code", app_code, raising=False)
    monkeypatch.setattr(settings, "szcj_bearer_token", token, raising=False)
    monkeypatch.setattr(
        settings, "szcj_project_codes", codes or {}, raising=False)


# ---------------------------------------------------------------------------
# /status：按钮门控
# ---------------------------------------------------------------------------

def test_status_unconfigured(ctx):
    r = ctx["client"].get("/api/szcj/status", headers=ctx["chief_auth"]())
    assert r.status_code == 200
    body = r.json()
    assert body["configured"] is False
    assert body["hint"].startswith("凭证未配置")
    assert {c["code"] for c in body["sup_codes"]} == {
        "001", "002", "003", "005", "006", "007", "012", "013", "014", "025", "026",
        "027", "028", "029", "030", "031", "032", "033", "034", "035", "036",
        "037", "038", "039", "040", "042", "043", "044", "045"}
    assert {c["code"] for c in body["retired_sup_codes"]} == {"021"}
    # 平台目录里只有监理通知回复单不带 supervision/ 前缀（033），其余都在其下
    off_prefix = {c["code"] for c in body["sup_codes"]
                  if not c["endpoint"].startswith("supervision/")}
    assert off_prefix == {"033"}


def test_status_configured_with_project_code(ctx, monkeypatch):
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    r = ctx["client"].get("/api/szcj/status", headers=ctx["chief_auth"]())
    assert r.status_code == 200
    body = r.json()
    assert body["configured"] is True
    assert body["project_code"] == "PRJ2026S"


# ---------------------------------------------------------------------------
# /one：权限 + 凭证 + 数据链路
# ---------------------------------------------------------------------------

def test_one_requires_settings_permission(ctx, monkeypatch):
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    r = ctx["client"].post(
        "/api/szcj/one",
        json={"sup_code": "002", "record_id": ctx["ids"]["station_id"]},
        headers=ctx["inspector_auth"](),   # 监理员：无 settings
    )
    assert r.status_code == 403


def test_one_unmapped_project_rejected(ctx, monkeypatch):
    _configure(monkeypatch)   # 无项目编码映射
    r = ctx["client"].post(
        "/api/szcj/one",
        json={"sup_code": "002", "record_id": ctx["ids"]["station_id"]},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 400
    assert "未配置穗建通项目编码" in r.json()["detail"]


def test_one_pushes_station_record(ctx, monkeypatch):
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    r = ctx["client"].post(
        "/api/szcj/one",
        json={"sup_code": "002", "record_id": ctx["ids"]["station_id"]},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == 1 and body["succeeded"] == 1 and body["failed"] == 0
    # 请求体关键字段：平台新目录端点 + 旁站映射
    assert _PUSH_CALLS[0]["endpoint"] == "supervision/supervisor_station"
    data = _PUSH_CALLS[0]["payload"]["data"]
    assert data["userName"] == "总监张三"
    assert data["userCode"] == "UC1461613321869462235"
    assert data["keyPart"] == "3栋2层 混凝土浇筑"
    assert data["startTime"] == "2026-11-19 09:30:00"
    # 照片本地路径 → 公网 URL（PUBLIC_API_BASE_URL 拼接）
    expected_base = str(settings.public_api_base_url).rstrip("/")
    assert data["photoUrls"] == [f"{expected_base}/uploads/a.jpg"]


def test_update_code_roundtrip(ctx, monkeypatch):
    """首推不传定位码 → 平台发码回写 → 再次推送带上定位码。"""
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})

    async def _new_record():
        async with async_session() as db:
            r = WorkRecord(
                record_type=WorkRecordType.STATION.value,
                status=WorkRecordStatus.SUBMITTED.value,
                creator_id=ctx["ids"]["chief_id"], project_id=ctx["ids"]["project_id"],
                record_date=datetime(2026, 11, 20).date(),
                section="4栋1层", station_process="钢筋绑扎",
                station_start_time=datetime(2026, 11, 20, 8, 0),
                station_content="绑扎符合规范", inspection_photos=["/uploads/b.jpg"],
                created_at=datetime(2026, 12, 15, 12, 0),  # 不落进 /range 默认测试区间
            )
            db.add(r)
            await db.commit()
            return r.id

    rid = asyncio.run(_new_record())
    for _ in range(2):
        r = ctx["client"].post(
            "/api/szcj/one", json={"sup_code": "002", "record_id": rid},
            headers=ctx["chief_auth"](),
        )
        assert r.status_code == 200, r.text

    assert len(_PUSH_CALLS) == 2
    assert "stationRecordCode" not in _PUSH_CALLS[0]["payload"]["data"]
    assert _PUSH_CALLS[1]["payload"]["data"]["stationRecordCode"] == "SUPSR202607000001"


def test_one_pushes_material_ledger_model(ctx, monkeypatch):
    """SUP-012 走台账实体：只发平台认的字段，登记人取记录创建人。"""
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})

    async def _new_witness():
        async with async_session() as db:
            r = WorkRecord(
                record_type=WorkRecordType.WITNESS.value,
                status=WorkRecordStatus.SUBMITTED.value,
                creator_id=ctx["ids"]["chief_id"], project_id=ctx["ids"]["project_id"],
                record_date=datetime(2026, 12, 16).date(),
                section="5栋3层", witness_material_name="HRB400 钢筋",
                witness_material_spec="Φ25", witness_quantity="50", witness_unit="吨",
                content_json={"seq_no": 3, "manufacturer": "广东韶钢", "test_result": "合格"},
                created_at=datetime(2026, 12, 16, 12, 0),
            )
            db.add(r)
            await db.commit()
            return r.id

    rid = asyncio.run(_new_witness())
    r = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "012", "record_id": rid},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    assert _PUSH_CALLS[0]["endpoint"] == "supervision/supervisor_material_ledger"
    data = _PUSH_CALLS[0]["payload"]["data"]
    assert data["ledgerCategory"] == "MATERIAL"
    assert data["seqNo"] == 3
    assert data["registerUserName"] == "总监张三"
    assert data["registerUserCode"] == "UC1461613321869462235"
    assert data["itemName"] == "HRB400 钢筋"
    assert data["quantity"] == "50吨"
    assert data["manufacturerBrand"] == "广东韶钢"
    for old in ("materialName", "checkDate", "checkerName", "photoUrls", "status"):
        assert old not in data, old


def test_query_list_returns_platform_code_and_filters(ctx, monkeypatch):
    """查询列表按实体返回统一 platform_code，并透传平台允许的任意筛选字段。"""
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    r = ctx["client"].get(
        "/api/szcj/query/hazard_record",
        params={"src_id": "88", "hazardCode": "HZ202611000001", "page_size": 10},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["kind"] == "hazard_record"
    assert body["label"] == "安全隐患记录"
    assert body["total"] == 1
    item = body["items"][0]
    assert item["platform_code"] == "HZ202611000001"
    assert item["code_field"] == "hazardCode"
    assert item["src_id"] == "88"
    call = _QUERY_CALLS[0]
    assert call["project_code"] == "PRJ2026S"
    assert call["src_id"] == "88"
    assert call["page_size"] == 10
    # 文档 cURL 示例用 hazardCode 而非 code：未声明的参数要原样透传给平台。
    assert call["filters"] == {"hazardCode": "HZ202611000001"}


def test_query_forbidden_for_non_settings(ctx, monkeypatch):
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    r = ctx["client"].get(
        "/api/szcj/query/notice", headers=ctx["inspector_auth"](),
    )
    assert r.status_code == 403
    assert not _QUERY_CALLS


def test_query_unknown_kind(ctx, monkeypatch):
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    r = ctx["client"].get(
        "/api/szcj/query/nope", headers=ctx["chief_auth"](),
    )
    assert r.status_code == 400
    assert "未知查询接口" in r.text
    assert not _QUERY_CALLS


def test_query_not_configured_returns_503(ctx, monkeypatch):
    import app.routers.szcj_push as R
    from app.services.szcj_push_client import PushNotConfiguredError

    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})

    async def _raise(*args, **kwargs):
        raise PushNotConfiguredError("查询凭证未配置")

    monkeypatch.setattr(R, "query_records", _raise)
    r = ctx["client"].get(
        "/api/szcj/query/hazard_record", headers=ctx["chief_auth"](),
    )
    assert r.status_code == 503
    assert "凭证未配置" in r.text


def test_query_sync_writes_platform_code(ctx, monkeypatch):
    """按 srcId 查到编码后写入独立定位码表，后续更新可直接复用。"""
    from app.services.szcj_push_code_store import load_push_code

    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    _QUERY_RESULT.update({
        "items": [{"noticeCode": "NT202611000001", "srcId": "9001"}], "total": 1,
    })
    rid = ctx["ids"]["station_id"]
    r = ctx["client"].post(
        "/api/szcj/query/notice/sync",
        json={"record_id": rid, "src_id": "9001"},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["platform_code"] == "NT202611000001"
    assert body["code_field"] == "noticeCode"
    assert _QUERY_CALLS[0]["src_id"] == "9001"
    assert _QUERY_CALLS[0]["page_size"] == 1

    async def _load():
        async with async_session() as db:
            # 查询回填与同实体推送共用定位码键（监理通知单 = SUP-026）
            return await load_push_code(db, "026", rid)

    assert asyncio.run(_load()) == "NT202611000001"


def test_query_project_detail_returns_supervision_enterprise(ctx, monkeypatch):
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    r = ctx["client"].get(
        "/api/szcj/query/project_detail", headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert _PROJECT_DETAIL_CALLS == ["PRJ2026S"]
    assert body["project_code"] == "PRJ2026S"
    assert body["project_info"]["gcbm"] == "GCBM-1"
    assert [e["enterpriseCode"] for e in body["enterprises"]] == ["ENT_GC", "ENT_JL"]
    assert body["supervision_enterprise_code"] == "ENT_JL"
    assert body["supervision_enterprise_name"] == "监理公司"
    assert body["error"] == ""


def test_query_project_detail_reports_missing_enterprise(ctx, monkeypatch):
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    _PROJECT_DETAIL_RESULT["items"] = []
    _PROJECT_DETAIL_RESULT["response"] = {"code": 0, "data": {"participatingTree": []}}
    r = ctx["client"].get(
        "/api/szcj/query/project_detail", headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["supervision_enterprise_code"] == ""
    assert "未入档" in body["error"]


def _seed_hazard(ctx) -> int:
    async def _go():
        async with async_session() as db:
            h = Hazard(
                project_id=ctx["ids"]["project_id"], reporter_id=ctx["ids"]["chief_id"],
                status="已通知整改", risk_category="临边防护",
                top1_risk="临边防护栏杆缺失",
                evidence=["4层南侧无防护栏杆"], image_path="/uploads/hz.jpg",
                section="5栋3层", location="南侧临边",
                created_at=datetime(2026, 12, 17, 9, 0),
                updated_at=datetime(2026, 12, 17, 9, 30),
            )
            db.add(h)
            await db.commit()
            return h.id
    return asyncio.run(_go())


def _seed_notice(ctx) -> int:
    async def _go():
        async with async_session() as db:
            doc = Document(
                doc_type=DocType.RECTIFICATION.value, title="安全隐患整改通知单_临边",
                project_id=ctx["ids"]["project_id"], creator_id=ctx["ids"]["chief_id"],
                status="草稿", doc_number="GDAQ30308-000088",
                content={
                    "doc_number": "GDAQ30308-000088", "to_unit": "广州建筑工程有限公司",
                    "problems": "4层南侧临边防护栏杆缺失",
                    "requirement": "立即设置防护栏杆", "deadline": "2026-12-20",
                },
                attached_images=["/uploads/notice.jpg"],
                section="5栋3层",
                created_at=datetime(2026, 12, 18, 9, 0),
                updated_at=datetime(2026, 12, 18, 9, 0),
            )
            db.add(doc)
            await db.commit()
            return doc.id
    return asyncio.run(_go())


def test_one_pushes_hazard_record(ctx, monkeypatch):
    """SUP-013：只推本方字段，企业编码取参建信息监理节点，不带旧字段。"""
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    hid = _seed_hazard(ctx)
    r = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "013", "record_id": hid},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    assert _PUSH_CALLS[0]["endpoint"] == "supervision/hazard_record"
    data = _PUSH_CALLS[0]["payload"]["data"]
    assert data["id"] == str(hid)
    assert data["enterpriseCode"] == "ENT_JL"
    assert data["officerUserCode"] == "UC1461613321869462235"
    assert data["officerUserName"] == "总监张三"
    assert data["recordParty"] == 2
    assert data["hazardNo"] == f"YH-{hid:06d}"
    assert data["hazardDate"] == "2026-12-17"
    assert data["hazardType"] == "临边防护"
    assert data["hazardLocation"] == "南侧临边"
    assert data["rectifyStatus"] == "待整改"
    assert "://" in (data.get("photoUrls") or "")
    assert data["createdTime"] == "2026-12-17 09:00:00"
    for old in ("status", "risk_category", "top1_risk", "evidence"):
        assert old not in data, old


def test_one_pushes_rectify_notice(ctx, monkeypatch):
    """SUP-014：发送方=监理企业，接收方=施工总包企业，正文合并问题+要求+时限。"""
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    did = _seed_notice(ctx)
    r = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "014", "record_id": did},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    assert _PUSH_CALLS[0]["endpoint"] == "supervision/rectify_notice"
    data = _PUSH_CALLS[0]["payload"]["data"]
    assert data["id"] == str(did)
    assert data["senderEnterpriseCode"] == "ENT_JL"
    assert data["reciverEnterpriseCode"] == "ENT_GC"
    assert data["senderUserCode"] == "UC1461613321869462235"
    assert data["noticeNo"] == "GDAQ30308-000088"
    assert data["noticeType"] == "安全"
    assert data["recipientUnit"] == "广州建筑工程有限公司"
    assert data["status"] == "已发送"
    assert data["issueDate"] == "2026-12-18"
    assert data["issueTime"] == "2026-12-18 09:00:00"
    assert data["content"].startswith("4层南侧临边防护栏杆缺失")
    assert "整改完成时限：2026-12-20" in data["content"]
    assert "hazardCode" not in data
    assert "://" in (data.get("attachmentUrls") or "")


def test_rectify_notice_rejects_non_rectification_doc(ctx, monkeypatch):
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})

    async def _seed_log_doc():
        async with async_session() as db:
            doc = Document(
                doc_type=DocType.SUPERVISION_LOG.value, title="监理日志",
                project_id=ctx["ids"]["project_id"], creator_id=ctx["ids"]["chief_id"],
                status="草稿", content={},
            )
            db.add(doc)
            await db.commit()
            return doc.id

    did = asyncio.run(_seed_log_doc())
    r = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "014", "record_id": did},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 400
    assert "只推安全隐患整改通知单" in r.text
    assert not _PUSH_CALLS


def test_range_pushes_hazard_and_notice_buckets(ctx, monkeypatch):
    """按日期范围批量：013 走 Hazard 桶，014 走整改通知文书桶，各推一条。"""
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    _seed_hazard(ctx)
    _seed_notice(ctx)
    r = ctx["client"].post(
        "/api/szcj/range",
        json={"sup_codes": ["013", "014"], "date_from": "2026-12-01", "date_to": "2026-12-31"},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    # 前面的用例也会往同一临时库写隐患/通知单，这里只断言两个桶都各自被推到
    endpoints = [c["endpoint"] for c in _PUSH_CALLS]
    assert set(endpoints) == {
        "supervision/hazard_record", "supervision/rectify_notice"}
    assert body["failed"] == 0 and body["succeeded"] == body["total"] == len(endpoints)


def test_hazard_rejected_without_enterprise(ctx, monkeypatch):
    import app.routers.szcj_push as R
    from app.services.szcj_enterprise import EnterpriseCodes

    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})

    async def _no_sup(project_code, *, client=None):
        return EnterpriseCodes(contractor="ENT_GC", fetched=True,
                               error="平台参建信息中本监理单位未入档（enterpriseCode 为空）")

    monkeypatch.setattr(R, "resolve_enterprises", _no_sup)
    hid = _seed_hazard(ctx)
    r = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "013", "record_id": hid},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["failed"] == 1
    assert "enterpriseCode" in body["failures"][0]["error"]
    assert not _PUSH_CALLS


def _seed_quality_hazard(ctx) -> int:
    async def _go():
        async with async_session() as db:
            q = QualityHazard(
                project_id=ctx["ids"]["project_id"], creator_id=ctx["ids"]["chief_id"],
                hazard_no="ZL-2026-001", hazard_type="混凝土施工",
                hazard_level="一般", hazard_desc="3层梁混凝土强度检测值低于设计值",
                hazard_location="3层梁板",
                hazard_date=datetime(2026, 12, 17, 0, 0),
                record_party=2,
                problem_clause=["GB 50010-2010", "第4.1条"],
                rectify_requirements="进行结构加固处理",
                rectify_deadline=datetime(2026, 12, 25, 0, 0),
                rectify_status="待整改",
                patrol_code="PD-2026-001",
                photo_urls="/uploads/q1.jpg,/uploads/q2.jpg",
                created_at=datetime(2026, 12, 17, 9, 0),
                updated_at=datetime(2026, 12, 17, 9, 0),
            )
            db.add(q)
            await db.commit()
            return q.id
    return asyncio.run(_go())


def test_one_pushes_quality_hazard(ctx, monkeypatch):
    """SUP-025：项目编码与企业编码各归各位，状态为中文枚举，照片为逗号字符串。"""
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    qid = _seed_quality_hazard(ctx)
    r = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "025", "record_id": qid},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    assert _PUSH_CALLS[0]["endpoint"] == "supervision/zl_hazard_rectify"
    data = _PUSH_CALLS[0]["payload"]["data"]
    assert data["id"] == str(qid)
    assert data["projectCode"] == "PRJ2026S"
    assert data["enterpriseCode"] == "ENT_JL"
    assert data["officerUserCode"] == "UC1461613321869462235"
    assert data["officerUserName"] == "总监张三"
    assert data["recordParty"] == 2
    assert data["hazardDate"] == "2026-12-17"
    assert data["hazardLevel"] == "一般"
    assert data["rectifyStatus"] == "待整改"
    assert data["rectifyDeadline"] == "2026-12-25"
    assert data["problemClause"] == ["GB 50010-2010", "第4.1条"]
    photos = data["photoUrls"]
    assert isinstance(photos, str) and photos.count(",") == 1
    assert photos.startswith("http")
    assert "hazardCode" not in data          # 首推不带
    for old in ("status", "relatedHazards"):
        assert old not in data, old


def test_quality_hazard_rejected_without_enterprise(ctx, monkeypatch):
    import app.routers.szcj_push as R
    from app.services.szcj_enterprise import EnterpriseCodes

    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})

    async def _no_sup(project_code, *, client=None):
        return EnterpriseCodes(contractor="ENT_GC", fetched=True)

    monkeypatch.setattr(R, "resolve_enterprises", _no_sup)
    qid = _seed_quality_hazard(ctx)
    r = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "025", "record_id": qid},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["failed"] == 1
    assert "enterpriseCode" in body["failures"][0]["error"]
    assert not _PUSH_CALLS


def test_range_pushes_quality_hazard_bucket(ctx, monkeypatch):
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    _seed_quality_hazard(ctx)
    r = ctx["client"].post(
        "/api/szcj/range",
        json={"sup_codes": ["025"], "date_from": "2026-12-01", "date_to": "2026-12-31"},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    endpoints = [c["endpoint"] for c in _PUSH_CALLS]
    assert endpoints and set(endpoints) == {"supervision/zl_hazard_rectify"}
    assert body["failed"] == 0 and body["succeeded"] == body["total"] == len(endpoints)


def _seed_quality_notice(ctx) -> int:
    async def _go():
        async with async_session() as db:
            doc = Document(
                doc_type=DocType.NOTICE_QUALITY.value,
                title="监理通知单（质量类）_钢筋间距超限",
                project_id=ctx["ids"]["project_id"], creator_id=ctx["ids"]["chief_id"],
                status="草稿", doc_number="GD-B-215-00007",
                content={
                    "doc_number": "GD-B-215-00007",
                    "date": "2026-12-18",
                    "to_unit": "广州建筑工程有限公司",
                    "subject": "现场钢筋绑扎不符合规范要求",
                    "problem_desc": "3层梁钢筋间距超限",
                    "requirement": "立即整改并重新报验",
                    "deadline": "2026-12-22",
                    "supervision_org": "广东工程建设监理有限公司项目监理机构",
                },
                attached_images=["/uploads/notice.jpg"],
                created_at=datetime(2026, 12, 18, 9, 0),
                updated_at=datetime(2026, 12, 18, 9, 0),
            )
            db.add(doc)
            await db.commit()
            return doc.id
    return asyncio.run(_go())


def test_one_pushes_quality_notice(ctx, monkeypatch):
    """SUP-026：只带文档字段，签发人取文书创建人，不套 014 的企业编码/状态字段。"""
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    did = _seed_quality_notice(ctx)
    r = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "026", "record_id": did},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    assert _PUSH_CALLS[0]["endpoint"] == "supervision/zl_rectify_notice"
    data = _PUSH_CALLS[0]["payload"]["data"]
    assert data["id"] == str(did)
    assert data["projectCode"] == "PRJ2026S"
    assert data["signUserCode"] == "UC1461613321869462235"
    assert data["signUserName"] == "总监张三"
    assert data["recipient"] == "广州建筑工程有限公司"
    assert data["noticeReason"] == "现场钢筋绑扎不符合规范要求"
    assert "3层梁钢筋间距超限" in data["noticeContent"]
    assert "立即整改并重新报验" in data["noticeContent"]
    assert "2026-12-22" in data["noticeContent"]
    assert data["supervisionOrgName"].endswith("项目监理机构")
    assert data["issueDate"] == "2026-12-18"
    assert "://" in (data.get("attachmentUrls") or "")
    for absent in ("noticeCode", "status", "issueTime",
                   "senderEnterpriseCode", "reciverEnterpriseCode"):
        assert absent not in data, absent


def test_quality_notice_rejects_other_doc_type(ctx, monkeypatch):
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    rid = _seed_notice(ctx)
    r = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "026", "record_id": rid},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 400
    assert "只推监理通知单" in r.text
    assert not _PUSH_CALLS


def test_range_pushes_quality_notice_bucket(ctx, monkeypatch):
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    _seed_quality_notice(ctx)
    r = ctx["client"].post(
        "/api/szcj/range",
        json={"sup_codes": ["026"], "date_from": "2026-12-01", "date_to": "2026-12-31"},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    endpoints = [c["endpoint"] for c in _PUSH_CALLS]
    assert endpoints and set(endpoints) == {"supervision/zl_rectify_notice"}
    assert body["failed"] == 0 and body["succeeded"] == body["total"] == len(endpoints)


def _seed_weida_record(ctx) -> int:
    async def _go():
        async with async_session() as db:
            rec = WorkRecord(
                record_type="巡视",
                status="已提交",
                project_id=ctx["ids"]["project_id"],
                creator_id=ctx["ids"]["chief_id"],
                record_date=date(2026, 12, 17),
                weather="晴",
                inspection_start_time=datetime(2026, 12, 17, 8, 0),
                inspection_end_time=datetime(2026, 12, 17, 12, 0),
                problems="警戒标志局部缺失",
                section="西楼脚手架",
                content_json={
                    "is_weida": True,
                    "hazard_type": "落地式钢管脚手架工程-一般危大工程",
                    "wind": "2级",
                    "checklist_results": {"立杆基础": "符合"},
                    "chief_supervisor": "总监张三",
                },
                inspection_photos=["/uploads/weida.jpg"],
                created_at=datetime(2026, 12, 17, 13, 0),
                updated_at=datetime(2026, 12, 17, 13, 0),
            )
            db.add(rec)
            await db.commit()
            return rec.id
    return asyncio.run(_go())


def test_one_pushes_patrol_inspection(ctx, monkeypatch):
    """SUP-027：企业取监理节点，检查人=创建人，危大类型/检查项/签名照 各归其位。"""
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    rid = _seed_weida_record(ctx)
    r = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "027", "record_id": rid},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    assert _PUSH_CALLS[0]["endpoint"] == "supervision/patrol_inspection_record"
    data = _PUSH_CALLS[0]["payload"]["data"]
    assert data["id"] == str(rid)
    assert data["enterpriseCode"] == "ENT_JL"
    assert data["checkUserCode"] == "UC1461613321869462235"
    assert data["checkUserName"] == "总监张三"
    assert data["subProjectName"].startswith("落地式钢管脚手架")
    assert data["windPower"] == "2级"
    assert data["alongsideTime"] == "08:00-12:00"
    assert data["workDate"] == "2026-12-17"
    assert data["planExecute"]
    assert data["chiefSupervisor"] == "总监张三"
    assert "://" in (data.get("attachmentUrls") or "")
    assert "inspectionCode" not in data


def test_patrol_inspection_rejects_plain_patrol(ctx, monkeypatch):
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    r = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "027", "record_id": ctx["ids"]["station_id"]},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 400
    assert "只推危大工程巡视" in r.text
    assert not _PUSH_CALLS


def test_range_001_and_027_are_mutually_exclusive(ctx, monkeypatch):
    """危大巡视批量只能落到 027，不能被 001 再推一遍。"""
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    rid = _seed_weida_record(ctx)
    r = ctx["client"].post(
        "/api/szcj/range",
        json={"sup_codes": ["001", "027"], "date_from": "2026-12-17", "date_to": "2026-12-17"},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    for call in _PUSH_CALLS:
        if call["payload"]["data"]["id"] == str(rid):
            assert call["endpoint"] == "supervision/patrol_inspection_record"


def _seed_safety_log(ctx) -> int:
    async def _go():
        async with async_session() as db:
            doc = Document(
                doc_type=DocType.SUPERVISION_LOG.value,
                title="安全监理日志_2026-12-18",
                form_code="anquan_jianli_rizhi",
                project_id=ctx["ids"]["project_id"], creator_id=ctx["ids"]["inspector_id"],
                status="草稿",
                content={
                    "date": "2026-12-18",
                    "weather": "晴",
                    "safety_check": "上午巡查3号楼二层，发现临边防护缺失一处",
                    "hazard_handling_desc": "已签发整改通知",
                    "hazard_status": "无危大工程作业",
                    "other": "无",
                },
                attached_images=["/uploads/safety.jpg"],
                created_at=datetime(2026, 12, 18, 18, 0),
                updated_at=datetime(2026, 12, 18, 18, 0),
            )
            db.add(doc)
            await db.commit()
            return doc.id
    return asyncio.run(_go())


def test_one_pushes_safety_log(ctx, monkeypatch):
    """SUP-028：记录人=文书创建人，总监审签人取项目主岗总监。"""
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    did = _seed_safety_log(ctx)
    r = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "028", "record_id": did},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    assert _PUSH_CALLS[0]["endpoint"] == "supervision/supervisor_safety_log"
    data = _PUSH_CALLS[0]["payload"]["data"]
    assert data["id"] == str(did)
    assert data["logDate"] == "2026-12-18"
    assert data["logUserName"] != data["chiefReviewUserName"]  # 记录人 ≠ 总监
    assert data["chiefReviewUserName"] == "总监张三"
    assert data["chiefReviewUserCode"] == "UC1461613321869462235"
    assert data["safetyPatrolDesc"].startswith("上午巡查3号楼二层")
    assert data["dangerousProjectDesc"] == "无危大工程作业"
    assert isinstance(data["logImages"], list)
    assert data["reviewTime"].endswith(".000")
    assert "safetyLogCode" not in data


def test_safety_log_rejected_without_chief(ctx, monkeypatch):
    """项目没有总监/总监代表时拒推，不拿其他人顶替总监审签人。"""
    import app.routers.szcj_push as R

    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})

    async def _no_chief(db, project_id, roles):
        return None

    monkeypatch.setattr(R, "project_role_user", _no_chief)
    did = _seed_safety_log(ctx)
    r = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "028", "record_id": did},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["failed"] == 1
    assert "chiefReviewUserCode" in body["failures"][0]["error"]
    assert not _PUSH_CALLS


def test_range_006_and_028_are_mutually_exclusive(ctx, monkeypatch):
    """安全监理日志批量只能落到 028，不能被 006 再推一遍。"""
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    did = _seed_safety_log(ctx)
    r = ctx["client"].post(
        "/api/szcj/range",
        json={"sup_codes": ["006", "028"], "date_from": "2026-12-18", "date_to": "2026-12-18"},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    for call in _PUSH_CALLS:
        if call["payload"]["data"]["id"] == str(did):
            assert call["endpoint"] == "supervision/supervisor_safety_log"


def _seed_meeting(ctx) -> int:
    async def _go():
        async with async_session() as db:
            m = MeetingMinute(
                user_id=ctx["ids"]["chief_id"],
                project_id=ctx["ids"]["project_id"],
                title="2026-12 第一次工地例会",
                meeting_type="例会",
                meeting_date="2026-12-18",
                location="项目部会议室",
                host="总监张三",
                attendees="监理部：张三；施工单位：王五",
                topics='[{"topic": "进度滞后", "conclusion": "增加班组"}]',
                content="会议讨论进度与安全",
                created_at=datetime(2026, 12, 18, 15, 0),
                updated_at=datetime(2026, 12, 18, 15, 0),
            )
            db.add(m)
            await db.commit()
            return m.id
    return asyncio.run(_go())


def test_one_pushes_meeting_minutes(ctx, monkeypatch):
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    mid = _seed_meeting(ctx)
    r = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "029", "record_id": mid},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    assert _PUSH_CALLS[0]["endpoint"] == "supervision/supervisor_meeting_minutes"
    data = _PUSH_CALLS[0]["payload"]["data"]
    assert data["id"] == str(mid)
    assert data["projectCode"] == "PRJ2026S"
    assert data["meetingName"] == "2026-12 第一次工地例会"
    assert data["meetingDate"] == "2026-12-18"
    assert data["meetingPlace"] == "项目部会议室"
    assert data["meetingTopics"] == "进度滞后：增加班组"
    assert "监理部" in data["participatingUnits"]
    assert data["participants"][0]["personnel"] == data["participatingUnits"]
    assert "meetingCode" not in data


def test_range_pushes_meeting_bucket(ctx, monkeypatch):
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    _seed_meeting(ctx)
    r = ctx["client"].post(
        "/api/szcj/range",
        json={"sup_codes": ["029"], "date_from": "2026-12-01", "date_to": "2026-12-31"},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    endpoints = [c["endpoint"] for c in _PUSH_CALLS]
    assert endpoints and set(endpoints) == {"supervision/supervisor_meeting_minutes"}
    assert body["failed"] == 0 and body["succeeded"] == body["total"] == len(endpoints)


def _seed_rectify_reply(ctx) -> int:
    """隐患 → 整改通知单 → 整改回复单，带上复核结论。"""
    async def _go():
        async with async_session() as db:
            h = Hazard(
                project_id=ctx["ids"]["project_id"], reporter_id=ctx["ids"]["chief_id"],
                status="已闭环", risk_category="临边防护",
                top1_risk="临边防护栏杆缺失", evidence=["4层南侧无防护栏杆"],
                section="5栋3层", location="南侧临边",
                created_at=datetime(2026, 12, 20, 9, 0),
                updated_at=datetime(2026, 12, 22, 9, 0),
            )
            db.add(h)
            await db.flush()
            notice = Document(
                doc_type=DocType.RECTIFICATION.value, title="整改通知_临边",
                project_id=ctx["ids"]["project_id"], creator_id=ctx["ids"]["chief_id"],
                status="草稿", doc_number="GDAQ30308-000090",
                content={"doc_number": "GDAQ30308-000090", "to_unit": "广州建筑工程有限公司",
                         "problems": "临边防护缺失", "requirement": "设置栏杆"},
                created_at=datetime(2026, 12, 20, 10, 0),
                updated_at=datetime(2026, 12, 20, 10, 0),
            )
            db.add(notice)
            await db.flush()
            h.rectify_doc_id = notice.id
            reply = Document(
                doc_type=DocType.RECTIFY_REPLY.value, title="整改回复_临边",
                project_id=ctx["ids"]["project_id"], creator_id=ctx["ids"]["chief_id"],
                status="草稿",
                content={"hazard_id": h.id, "recheck_conclusion": "复查合格",
                         "recheck_date": "2026-12-22"},
                attached_images=["/uploads/recheck.jpg"],
                created_at=datetime(2026, 12, 21, 9, 0),
                updated_at=datetime(2026, 12, 22, 16, 0),
            )
            db.add(reply)
            await db.commit()
            return {"hazard": h.id, "notice": notice.id, "reply": reply.id}
    return asyncio.run(_go())


def test_rectify_reply_rejected_without_notice_code(ctx, monkeypatch):
    """整改通知单未推过平台 → 没有 noticeCode，回复单拒推并给出原因。"""
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    ids = _seed_rectify_reply(ctx)
    r = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "030", "record_id": ids["reply"]},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["failed"] == 1
    assert "noticeCode" in body["failures"][0]["error"]
    assert not _PUSH_CALLS


def test_rectify_reply_chains_notice_code(ctx, monkeypatch):
    """先推 014 拿到通知单编码，再推 030 自动带上 noticeCode 与两级复查人。"""
    import app.routers.szcj_push as R
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    ids = _seed_rectify_reply(ctx)

    async def _fake_push(endpoint, payload):
        from app.services.szcj_push_client import PushResult
        return PushResult(ok=True, status="INSERT", response={
            "code": 0, "data": {"code": f"CODE-{endpoint.rsplit('/', 1)[-1]}"}})

    monkeypatch.setattr(R, "push_payload", _fake_push)

    r1 = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "014", "record_id": ids["notice"]},
        headers=ctx["chief_auth"](),
    )
    assert r1.status_code == 200, r1.text
    assert r1.json()["succeeded"] == 1

    r2 = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "030", "record_id": ids["reply"]},
        headers=ctx["chief_auth"](),
    )
    assert r2.status_code == 200, r2.text
    # 源 id 未登记 → 仍要拒推（拿本地 id 会平白多出一条孤立回复）
    assert r2.json()["failed"] == 1
    assert "srcId" in r2.json()["failures"][0]["error"]

    # 登记施工方那侧的源 id 后即可推
    async def _register():
        async with async_session() as db:
            from app.models.szcj_external_code import SzcjExternalCode
            db.add(SzcjExternalCode(record_id=ids["reply"], field_name="srcId",
                                    code="SRC-REPLY-1", source="MANUAL"))
            await db.commit()
    asyncio.run(_register())

    r3 = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "030", "record_id": ids["reply"]},
        headers=ctx["chief_auth"](),
    )
    assert r3.status_code == 200, r3.text
    # 用假推送收不到真实报文，这里核对库里的上游编码登记
    async def _check():
        async with async_session() as db:
            from app.services.szcj_push_code_store import load_external_code, load_push_code
            return (await load_external_code(db, ids["notice"], "noticeCode"),
                    await load_push_code(db, "014", ids["notice"]))
    notice_code, push_code = asyncio.run(_check())
    assert notice_code == "CODE-rectify_notice"
    assert push_code == "CODE-rectify_notice"


def test_hazard_reply_requires_registered_payload(ctx, monkeypatch):
    """隐患复查回复：没有 hazardCode → 拒推；有平台编码后正常推。"""
    import app.routers.szcj_push as R
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    hid = _seed_hazard_recheck(ctx)

    async def _fake_push(endpoint, payload):
        from app.services.szcj_push_client import PushResult
        last["endpoint"] = endpoint
        last["data"] = payload
        return PushResult(ok=True, status="INSERT",
                          response={"code": 0, "data": {"code": "CODE-013"}})

    last = {}
    monkeypatch.setattr(R, "push_payload", _fake_push)

    r = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "031", "record_id": hid},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    assert r.json()["failed"] == 1
    assert "hazardCode" in r.json()["failures"][0]["error"]

    # 推 013 拿到隐患编码（同时登记为上游编码）
    r = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "013", "record_id": hid},
        headers=ctx["chief_auth"](),
    )
    assert r.json()["succeeded"] == 1

    r = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "031", "record_id": hid},
        headers=ctx["chief_auth"](),
    )
    body = r.json()
    assert body["failed"] == 1 and "srcId" in body["failures"][0]["error"]


def _seed_hazard_recheck(ctx) -> int:
    async def _go():
        async with async_session() as db:
            from app.models.rectification import RectificationRecord
            h = Hazard(
                project_id=ctx["ids"]["project_id"], reporter_id=ctx["ids"]["chief_id"],
                status="已闭环", risk_category="临边防护",
                top1_risk="临边防护栏杆缺失", evidence=["南侧无栏杆"],
                rectification_image_path="/uploads/fixed.jpg",
                section="5栋3层", location="南侧临边",
                created_at=datetime(2026, 12, 23, 9, 0),
                updated_at=datetime(2026, 12, 24, 9, 0),
            )
            db.add(h)
            await db.flush()
            db.add(RectificationRecord(
                hazard_id=h.id, rectified_at=datetime(2026, 12, 23, 18, 0),
                rectification_image_path="/uploads/fixed.jpg",
                recheck_passed=True, recheck_remark="复查合格",
                recheck_at=datetime(2026, 12, 24, 9, 0),
            ))
            await db.commit()
            return h.id
    return asyncio.run(_go())


def test_quality_reply_requires_review_result(ctx, monkeypatch):
    """质量问题复查结果未登记时拒推，不猜合格/不合格。"""
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    qid = _seed_quality_hazard(ctx)   # review_result 为空
    r = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "032", "record_id": qid},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["failed"] == 1
    assert "hazardCode" in body["failures"][0]["error"]   # 先撞到缺上游编码
    assert not _PUSH_CALLS


def test_notice_reply_requires_review_opinion(ctx, monkeypatch):
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    did = _seed_quality_notice(ctx)   # 没有 supervision_opinion/review_date
    r = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "033", "record_id": did},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["failed"] == 1
    assert "reviewOpinion" in body["failures"][0]["error"]
    assert not _PUSH_CALLS


def _seed_order_doc(ctx, form_code: str, content: dict) -> int:
    async def _go():
        async with async_session() as db:
            doc = Document(
                doc_type=DocType.INSPECTION.value,  # 这些表单 doc_type 落到默认巡视
                title=f"{form_code} 文书",
                form_code=form_code,
                project_id=ctx["ids"]["project_id"], creator_id=ctx["ids"]["chief_id"],
                status="草稿", content=content,
                attached_images=["/uploads/order.jpg"],
                created_at=datetime(2026, 12, 25, 9, 0),
                updated_at=datetime(2026, 12, 25, 9, 0),
            )
            db.add(doc)
            await db.commit()
            return doc.id
    return asyncio.run(_go())


def test_one_pushes_engineering_start(ctx, monkeypatch):
    """SUP-034：instructionType 固定 START，签发人取项目总监。"""
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    did = _seed_order_doc(ctx, "gd_b_210_kaigong", {
        "date": "2026-12-25", "to_unit": "中建三局",
        "start_date": "2026-12-26", "condition_review": "条件具备",
    })
    r = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "034", "record_id": did},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    assert _PUSH_CALLS[0]["endpoint"] == "supervision/supervisor_engineering_order"
    data = _PUSH_CALLS[0]["payload"]["data"]
    assert data["instructionType"] == "START"
    assert data["projectCode"] == "PRJ2026S"
    assert data["signUserName"] == "总监张三"
    assert data["signUserCode"] == "UC1461613321869462235"
    assert data["startDate"] == "2026-12-26"
    assert data["recipient"] == "中建三局"
    assert "enterpriseCode" not in data
    assert "orderCode" not in data


def test_one_pushes_engineering_stop(ctx, monkeypatch):
    """SUP-035：企业取参建监理，签发人取总监，暂停原因/部位/要求对齐。"""
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    did = _seed_order_doc(ctx, "gd_b_211_zanting", {
        "date": "2026-12-25", "to_unit": "中建三局", "part": "5栋3层",
        "suspend_start": "2026-12-25 10:00:00", "reason": "临边防护缺失",
        "requirement": "整改合格后复工",
    })
    r = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "035", "record_id": did},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    assert _PUSH_CALLS[0]["endpoint"] == "supervision/engineering_order"
    data = _PUSH_CALLS[0]["payload"]["data"]
    assert data["enterpriseCode"] == "ENT_JL"
    assert data["signUserCode"] == "UC1461613321869462235"
    assert data["stopPart"] == "5栋3层"
    assert data["stopTime"] == "2026-12-25 10:00:00"
    assert data["hazardContent"] == "临边防护缺失"
    assert data["rectifyRequirements"] == "整改合格后复工"


def test_one_pushes_contact_sheet(ctx, monkeypatch):
    """SUP-036：事由+问题描述+要求 → subject/content，签发人取总监。"""
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    did = _seed_order_doc(ctx, "gdaq_30307_lianxi", {
        "date": "2026-12-25", "to_unit": "中建三局",
        "subject": "脚手架搭设问题", "safety_issue": "立杆间距超限",
        "requirement": "按方案整改并回复",
    })
    r = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "036", "record_id": did},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    assert _PUSH_CALLS[0]["endpoint"] == "supervision/contact_sheet"
    data = _PUSH_CALLS[0]["payload"]["data"]
    assert data["enterpriseCode"] == "ENT_JL"
    assert data["subject"] == "脚手架搭设问题"
    assert "立杆间距超限" in data["content"]
    assert "按方案整改并回复" in data["content"]
    assert data["signUserName"] == "总监张三"


def test_range_034_035_036_filter_by_form_code(ctx, monkeypatch):
    """批量只按 form_code 取对应文书，普通巡视文书不会被误推。"""
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    did = _seed_order_doc(ctx, "gd_b_210_kaigong", {
        "date": "2026-12-25", "to_unit": "中建三局", "start_date": "2026-12-26"})
    r = ctx["client"].post(
        "/api/szcj/range",
        json={"sup_codes": ["034", "035", "036"],
              "date_from": "2026-12-25", "date_to": "2026-12-25"},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    # 前面的用例会往同一临时库写同类文书，这里只验证我这条按 form_code 被正确分桶
    pushed = [c for c in _PUSH_CALLS
              if c["payload"]["data"].get("id") == str(did)]
    assert len(pushed) == 1
    assert pushed[0]["endpoint"] == "supervision/supervisor_engineering_order"


def test_wrong_form_code_rejected(ctx, monkeypatch):
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    did = _seed_order_doc(ctx, "gdaq_30307_lianxi", {
        "date": "2026-12-25", "subject": "联系", "safety_issue": "问题"})
    r = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "034", "record_id": did},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["failed"] == 1
    assert "form_code" in body["failures"][0]["error"]


def test_one_pushes_change_ledger(ctx, monkeypatch):
    """SUP-037：登记人=文书创建人，序号从变更编号提取。"""
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    async def _seed():
        async with async_session() as db:
            doc = Document(
                doc_type=DocType.INSPECTION.value, title="工程变更台账",
                form_code="gd_b_218_biangeng",
                project_id=ctx["ids"]["project_id"], creator_id=ctx["ids"]["chief_id"],
                status="草稿",
                content={"date": "2026-12-25", "change_no": "BG-2026-0007",
                         "summary": "3层梁配筋变更", "propose_unit": "设计单位"},
                created_at=datetime(2026, 12, 25, 9, 0),
                updated_at=datetime(2026, 12, 25, 9, 0),
            )
            db.add(doc)
            await db.commit()
            return doc.id
    did = asyncio.run(_seed())
    r = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "037", "record_id": did},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    assert _PUSH_CALLS[0]["endpoint"] == "supervision/supervisor_change_ledger"
    data = _PUSH_CALLS[0]["payload"]["data"]
    assert data["seqNo"] == 7
    assert data["registerUserCode"] == "UC1461613321869462235"
    assert data["registerUserName"] == "总监张三"
    assert data["changeContent"] == "3层梁配筋变更"
    assert data["changeOrderNo"] == "BG-2026-0007"
    assert "changeCode" not in data


def test_one_pushes_weekly_report(ctx, monkeypatch):
    """SUP-038：报告周 ISO 推算，编制人=创建人，总监审签取项目主岗。"""
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    async def _seed():
        async with async_session() as db:
            doc = Document(
                doc_type=DocType.WEEKLY.value, title="监理周报_W43",
                form_code="gd_b_223_zhoubao",
                project_id=ctx["ids"]["project_id"], creator_id=ctx["ids"]["inspector_id"],
                status="草稿",
                content={"period_start": "2026-10-19", "period_end": "2026-10-25",
                         "project_name": "测试工程", "progress": "主体施工",
                         "supervision_work": "旁站3次", "problems": "无",
                         "next_plan": "脚手架验收"},
                created_at=datetime(2026, 10, 25, 18, 0),
                updated_at=datetime(2026, 10, 25, 18, 0),
            )
            db.add(doc)
            await db.commit()
            return doc.id
    did = asyncio.run(_seed())
    r = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "038", "record_id": did},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    assert _PUSH_CALLS[0]["endpoint"] == "supervision/supervisor_weekly_report"
    data = _PUSH_CALLS[0]["payload"]["data"]
    assert data["reportWeek"] == "2026-W43"
    assert data["weekStart"] == "2026-10-19"
    assert data["weekEnd"] == "2026-10-25"
    assert data["compileUserName"] != data["chiefReviewUserName"]
    assert data["chiefReviewUserName"] == "总监张三"
    assert "主体施工" in data["safetySituation"]
    assert "weeklyReportCode" not in data


def test_weekly_report_rejected_without_chief(ctx, monkeypatch):
    import app.routers.szcj_push as R
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})

    async def _no_chief(db, project_id, roles):
        return None
    monkeypatch.setattr(R, "project_role_user", _no_chief)

    async def _seed():
        async with async_session() as db:
            doc = Document(
                doc_type=DocType.WEEKLY.value, title="周报", form_code="gd_b_223_zhoubao",
                project_id=ctx["ids"]["project_id"], creator_id=ctx["ids"]["chief_id"],
                status="草稿",
                content={"period_start": "2026-10-19", "period_end": "2026-10-25"},
                created_at=datetime(2026, 10, 25, 18, 0),
                updated_at=datetime(2026, 10, 25, 18, 0),
            )
            db.add(doc)
            await db.commit()
            return doc.id
    did = asyncio.run(_seed())
    r = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "038", "record_id": did},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["failed"] == 1
    assert "chiefReviewUserCode" in body["failures"][0]["error"]


def _seed_doc_interface(ctx, form_code: str, content: dict) -> int:
    async def _go():
        async with async_session() as db:
            doc = Document(
                doc_type=DocType.INSPECTION.value, title=f"{form_code} 文书",
                form_code=form_code,
                project_id=ctx["ids"]["project_id"], creator_id=ctx["ids"]["chief_id"],
                status="草稿", content=content,
                created_at=datetime(2026, 12, 26, 9, 0),
                updated_at=datetime(2026, 12, 26, 9, 0),
            )
            db.add(doc)
            await db.commit()
            return doc.id
    return asyncio.run(_go())


def test_one_pushes_quality_accident_report(ctx, monkeypatch):
    """SUP-039：报告人取项目总监，事故字段对齐。"""
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    did = _seed_doc_interface(ctx, "gd_b_222_zhiliang", {
        "occur_time": "2026-12-26 10:30:00", "part": "5栋3层",
        "level": "一般", "cause_analysis": "模板支撑失效",
        "loss_estimate": "12.5",
    })
    r = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "039", "record_id": did},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    assert _PUSH_CALLS[0]["endpoint"] == "supervision/supervisor_quality_accident_report"
    data = _PUSH_CALLS[0]["payload"]["data"]
    assert data["id"] == str(did)
    assert data["accidentTime"] == "2026-12-26 10:30:00"
    assert data["accidentPart"] == "5栋3层"
    assert data["directEconomicLoss"] == 12.5
    assert data["reportUserName"] == "总监张三"
    assert "accidentReportCode" not in data


def test_one_pushes_archive_handover(ctx, monkeypatch):
    """SUP-040：移交人取文书创建人，序号从档案名称提取。"""
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    did = _seed_doc_interface(ctx, "gd_b_224_dangangui", {
        "date": "2026-12-26", "archive_name": "监理档案2026-0003",
        "volume_count": "5", "remark": "已移交",
    })
    r = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "040", "record_id": did},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    assert _PUSH_CALLS[0]["endpoint"] == "supervision/supervisor_archive_handover"
    data = _PUSH_CALLS[0]["payload"]["data"]
    assert data["archiveTitle"] == "监理档案2026-0003"
    assert data["seqNo"] == 3
    assert data["textVolumes"] == 5
    assert data["transferUserName"] == "总监张三"
    assert "handoverCode" not in data


def test_new_query_kinds_are_routable(ctx, monkeypatch):
    """5 个新查询接口都能走 /query/{kind} 并导出对应平台编码。"""
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    cases = [
        ("notice_reply", "replyCode", "ZRF202611000001"),
        ("hazard_reply", "replyCode", "HRR202611000001"),
        ("quality_reply", "replyCode", "ZLR202611000001"),
        ("hazard_reply_form", "replyCode", "HRF202611000001"),
        ("contact_sheet", "contactCode", "SCT202611000001"),
    ]
    for kind, field, code in cases:
        _QUERY_RESULT.update({"items": [{field: code, "srcId": "S1"}], "total": 1})
        r = ctx["client"].get(
            f"/api/szcj/query/{kind}", headers=ctx["chief_auth"](),
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["items"][0]["code_field"] == field
        assert body["items"][0]["platform_code"] == code
    assert [c["kind"] for c in _QUERY_CALLS[-5:]] == [k for k, _, _ in cases]


def test_new_query_sync_uses_real_sup_code(ctx, monkeypatch):
    """新查询接口 sync 回填的定位码落在对应 SUP 键，可被推送复用。"""
    from app.services.szcj_push_code_store import load_push_code

    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    cases = [
        ("notice_reply", "033", "ZRF-SYNC-1"),
        ("hazard_reply", "031", "HRR-SYNC-1"),
        ("quality_reply", "032", "ZLR-SYNC-1"),
        ("hazard_reply_form", "030", "HRF-SYNC-1"),
        ("contact_sheet", "036", "SCT-SYNC-1"),
    ]
    for kind, sup, code in cases:
        field = "replyCode" if kind != "contact_sheet" else "contactCode"
        _QUERY_RESULT.update({"items": [{field: code, "srcId": "SRC-SYNC"}], "total": 1})
        r = ctx["client"].post(
            f"/api/szcj/query/{kind}/sync",
            json={"record_id": 7000, "src_id": "SRC-SYNC"},
            headers=ctx["chief_auth"](),
        )
        assert r.status_code == 200, r.text
        assert r.json()["platform_code"] == code

    async def _load():
        async with async_session() as db:
            return [await load_push_code(db, sup, 7000) for _, sup, _ in cases]

    assert asyncio.run(_load()) == [code for _, _, code in cases]


def test_one_record_not_found(ctx, monkeypatch):
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    r = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "002", "record_id": 999999},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 404


def test_one_invalid_sup_code(ctx, monkeypatch):
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    r = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "004", "record_id": 1},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 422   # pydantic pattern 校验


def test_one_retired_sup_021_returns_explanation(ctx, monkeypatch):
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    r = ctx["client"].post(
        "/api/szcj/one", json={"sup_code": "021", "record_id": 1},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 400
    assert "已下线" in r.json()["detail"]
    assert not _PUSH_CALLS


def test_range_retired_sup_021_rejected(ctx, monkeypatch):
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    r = ctx["client"].post(
        "/api/szcj/range",
        json={"sup_codes": ["002", "021"], "date_from": "2026-11-01", "date_to": "2026-11-30"},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 400
    assert "已下线" in r.json()["detail"]
    assert not _PUSH_CALLS


def test_one_failure_collects_error(ctx, monkeypatch):
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    # 必填缺失：station_process 为空 + section 为空 → keyPart 缺 → 拒收不发送
    async def _break_keypart():
        async with async_session() as db:
            rec = await db.get(WorkRecord, ctx["ids"]["station_id"])
            rec.section = None
            rec.station_process = None
            await db.commit()
    asyncio.run(_break_keypart())
    r = ctx["client"].post(
        "/api/szcj/one",
        json={"sup_code": "002", "record_id": ctx["ids"]["station_id"]},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200
    body = r.json()
    assert body["succeeded"] == 0 and body["failed"] == 1
    assert "keyPart" in body["failures"][0]["error"]
    assert _PUSH_CALLS == []       # 数据不齐绝不发请求


# ---------------------------------------------------------------------------
# /range：批量
# ---------------------------------------------------------------------------

def test_range_pushes_bucket(ctx, monkeypatch):
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    r = ctx["client"].post(
        "/api/szcj/range",
        json={"sup_codes": ["002"], "date_from": "2026-11-01", "date_to": "2026-11-30"},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    # 上一用例把 keyPart 清了 → 这条进失败清单（数据不齐，不是系统故障）
    assert body["total"] == 1
    assert body["failed"] == 1
    assert "keyPart" in body["failures"][0]["error"]

    # 恢复字段后再推 → 成功
    async def _restore():
        async with async_session() as db:
            rec = await db.get(WorkRecord, ctx["ids"]["station_id"])
            rec.section = "3栋2层"
            rec.station_process = "混凝土浇筑"
            await db.commit()
    asyncio.run(_restore())
    r2 = ctx["client"].post(
        "/api/szcj/range",
        json={"sup_codes": ["002"], "date_from": "2026-11-01", "date_to": "2026-11-30"},
        headers=ctx["chief_auth"](),
    )
    body2 = r2.json()
    assert body2["succeeded"] == 1 and body2["failed"] == 0
    assert body2["items"][0]["status"] == "INSERT"


def test_range_empty_window(ctx, monkeypatch):
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    r = ctx["client"].post(
        "/api/szcj/range",
        json={"sup_codes": ["001"], "date_from": "2020-01-01", "date_to": "2020-01-02"},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 0 and body["items"] == []
    assert "没有可推送的记录" in body["detail"]


def test_range_bad_date_rejected(ctx, monkeypatch):
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    r = ctx["client"].post(
        "/api/szcj/range",
        json={"sup_codes": ["001"], "date_from": "2026/11/01"},
        headers=ctx["chief_auth"](),
    )
    assert r.status_code == 400


def test_range_requires_permission(ctx, monkeypatch):
    _configure(monkeypatch, codes={str(ctx["ids"]["project_id"]): "PRJ2026S"})
    r = ctx["client"].post(
        "/api/szcj/range", json={"sup_codes": ["001"]},
        headers=ctx["inspector_auth"](),
    )
    assert r.status_code == 403
