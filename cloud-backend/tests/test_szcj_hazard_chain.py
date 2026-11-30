# -*- coding: utf-8 -*-
"""SUP-013/014 端到端的小型冒烟（仅模块契约，避免与 router 用例重复）。

真正的路由级用例在 tests/test_szcj_push_router.py；这里只断言映射器与
平台文档的必填集合严格一致，防止文档变更后悄悄少发字段。
"""
from __future__ import annotations

import pytest

from app.services.szcj_batch_mappers import map_sup013, map_sup014
from app.services.szcj_field_converters import UPDATE_CODE_FIELDS
from app.services.szcj_query_client import QUERY_ENDPOINTS


def test_update_codes_registered_for_new_sup():
    assert UPDATE_CODE_FIELDS["013"] == "hazardCode"
    assert UPDATE_CODE_FIELDS["014"] == "noticeCode"


def test_query_kinds_cover_the_first_batch():
    # 已接入的查询接口：首批（隐患/质量问题/通知单/参建信息）
    # + 2026-11-27 补齐的整改回复链与安全联系单。
    assert set(QUERY_ENDPOINTS) == {
        "hazard_record", "quality_record", "notice", "project_detail",
        "notice_reply", "hazard_reply", "quality_reply",
        "hazard_reply_form", "contact_sheet",
    }


def test_sup013_required_set_matches_platform():
    with pytest.raises(Exception) as exc:
        map_sup013(
            {"id": 1},
            project_code="", enterprise_code="",
            officer_user_code="", officer_user_name="",
        )
    text = str(exc.value)
    for field in ("projectCode", "enterpriseCode",
                  "officerUserCode", "officerUserName"):
        assert field in text
    # id 缺失也要拦截
    with pytest.raises(Exception, match="id"):
        map_sup013(
            {}, project_code="PRJ", enterprise_code="ENT",
            officer_user_code="UC", officer_user_name="张三",
        )


def test_sup014_required_set_matches_platform():
    with pytest.raises(Exception) as exc:
        map_sup014(
            {"id": 1},
            project_code="", sender_user_code="", sender_enterprise_code="",
            reciver_enterprise_code="", notice_no="", recipient_unit="", content="",
            issue_date="", issue_time="",
        )
    text = str(exc.value)
    # noticeType / status 有文档默认值（安全 / 已发送），只有显式传空才拦截
    for field in ("projectCode", "senderUserCode", "senderEnterpriseCode",
                  "noticeNo", "issueDate", "issueTime",
                  "recipientUnit", "reciverEnterpriseCode", "content"):
        assert field in text
    with pytest.raises(Exception, match="noticeType"):
        map_sup014(
            {"id": 1}, project_code="PRJ", sender_user_code="UC",
            sender_enterprise_code="ENT_JL", reciver_enterprise_code="ENT_GC",
            notice_no="NO-1", recipient_unit="施工方", content="内容",
            notice_type="",
        )
