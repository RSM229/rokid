import asyncio
from types import SimpleNamespace

from app.routers.hazard import HazardReplyDocRequest, RecheckRequest, create_reply_doc, recheck_hazard
from app.services import hazard_rectification


def _user():
    return SimpleNamespace(id=4, username="tester", real_name="陈宇文", supervisor_level="专业监理工程师", project_id=7)


def test_recheck_wrapper_delegates_to_service(monkeypatch):
    captured = {}

    async def fake(db, *, hazard_id, project_id, user, passed, remark):
        captured.update(db=db, hazard_id=hazard_id, project_id=project_id, user=user, passed=passed, remark=remark)
        return {"hazard_id": hazard_id, "status": "closed", "passed": passed}

    monkeypatch.setattr(hazard_rectification, "recheck_hazard", fake)
    db = object()
    result = asyncio.run(recheck_hazard(
        17, RecheckRequest(passed=True, remark="ok"), user=_user(), db=db,
    ))
    assert result["passed"] is True
    assert captured["hazard_id"] == 17
    assert captured["project_id"] == 7
    assert captured["remark"] == "ok"
    assert captured["db"] is db


def test_reply_wrapper_delegates_to_service(monkeypatch):
    captured = {}

    async def fake(db, *, hazard_id, project_id, user, rectify_desc, rechecker):
        captured.update(hazard_id=hazard_id, project_id=project_id, rectify_desc=rectify_desc, rechecker=rechecker)
        return {"doc_id": 9, "hazard_id": hazard_id, "form_code": "gdaq_30309_huifu", "doc_status": "草稿", "hazard_status": "已发整改通知", "chain_stage": "已回复", "docx_url": "/exports/x.docx"}

    monkeypatch.setattr(hazard_rectification, "create_reply_doc", fake)
    result = asyncio.run(create_reply_doc(
        17, HazardReplyDocRequest(rectify_desc="已完成", rechecker="李四"), user=_user(), db=object(),
    ))
    assert result["doc_id"] == 9
    assert captured["hazard_id"] == 17
    assert captured["project_id"] == 7
    assert captured["rectify_desc"] == "已完成"
    assert captured["rechecker"] == "李四"
