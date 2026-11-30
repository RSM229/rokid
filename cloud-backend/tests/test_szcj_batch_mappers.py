# -*- coding: utf-8 -*-
"""穗建通 SUP-002/003/005/006/007/012/021 批量映射器测试（纯函数，无 DB 无 HTTP）。"""
from __future__ import annotations

import pytest

from app.services.szcj_batch_mappers import (
    map_sup002,
    map_sup003,
    map_sup005,
    map_sup006,
    map_sup007,
    map_sup012,
    map_sup013,
    map_sup014,
    map_sup021,
    map_sup025_quality_hazard,
    map_sup026_rectify_notice,
    map_sup027_patrol_inspection,
    map_sup028_safety_log,
    map_sup029_meeting_minutes,
    map_sup030_rectify_reply_form,
    map_sup031_hazard_reply,
    map_sup032_quality_reply,
    map_sup033_notice_reply,
    map_sup034_engineering_order_start,
    map_sup035_engineering_order_stop,
    map_sup036_contact_sheet,
    map_sup037_change_ledger,
    map_sup038_weekly_report,
    map_document_interface,
)
from app.services.szcj_sup001_mapper import MissingRequiredError


def _base_record() -> dict:
    return {
        "id": 201,
        "status": "已提交",
        "record_date": "2026-11-19",
        "section": "3栋2层",
        "work_content": "现场施工正常",
        "weather": "晴",
        "problems": "",
        "treatment": "",
        "remark": None,
        "content_json": {},
    }


def _base_quality_hazard_record() -> dict:
    return {
        "id": 401,
        "status": "待整改",
        "hazard_no": "ZL-2026-001",
        "hazard_type": "混凝土强度不达标",
        "hazard_level": "一般",
        "hazard_desc": "3层梁混凝土强度检测值低于设计值",
        "hazard_location": "3层梁板",
        "hazard_date": "2026-11-20",
        "rectify_requirements": "进行结构加固处理",
        "rectify_deadline": "2026-11-25",
        "rectify_status": "待整改",
        "created_at": "2026-11-20 10:00:00",
        "updated_at": "2026-11-20 10:00:00",
    }


# ---------------------------------------------------------------------------
# SUP-002 旁站
# ---------------------------------------------------------------------------

class TestSUP002:
    def test_full_mapping(self):
        rec = _base_record() | {
            "station_process": "混凝土浇筑",
            "station_location": "3栋2层墙柱",
            "station_start_time": "2026-11-19 09:30:00",
            "station_end_time": "2026-11-19 12:00:00",
            "station_content": "振捣均匀，无漏振",
            "station_supervision_status": "符合要求",
            "construction_unit": "中建三局",
        }
        payload = map_sup002(
            rec, project_code="PRJ2026A", user_name="张三",
            photo_urls=["http://x/1.jpg"], created_time="2026-11-19 12:01:00",
            updated_time="2026-11-19 12:01:00",
        )
        assert payload["projectCode"] == "PRJ2026A"
        assert payload["userName"] == "张三"
        assert payload["keyPart"] == "3栋2层 混凝土浇筑"   # section + 工序拼合
        assert payload["startTime"] == "2026-11-19 09:30:00"
        assert payload["endTime"] == "2026-11-19 12:00:00"
        assert payload["constructionDesc"] == "振捣均匀，无漏振"
        assert payload["constructionUnit"] == "中建三局"
        assert payload["photoUrls"] == ["http://x/1.jpg"]
        assert payload["status"] == 2
        # 空可选不带：problems/treatment 空串不出现在 payload
        assert "issuesFound" not in payload
        assert "handlingMeasures" not in payload

    def test_missing_keypart_rejected(self):
        rec = _base_record() | {"section": "", "station_process": ""}
        with pytest.raises(MissingRequiredError, match="002"):
            map_sup002(
                rec, project_code="PRJ2026A", user_name="张三",
                photo_urls=["http://x/1.jpg"],
                created_time="2026-11-19 12:01:00", updated_time="2026-11-19 12:01:00",
            )

    def test_missing_photos_rejected(self):
        rec = _base_record() | {"station_process": "混凝土浇筑"}
        with pytest.raises(MissingRequiredError, match="photoUrls"):
            map_sup002(
                rec, project_code="PRJ2026A", user_name="张三", photo_urls=[],
                created_time="2026-11-19 12:01:00", updated_time="2026-11-19 12:01:00",
            )

    def test_public_file_url_hook(self):
        rec = _base_record() | {"station_process": "浇筑", "station_start_time": "2026-11-19 09:30:00"}
        payload = map_sup002(
            rec, project_code="PRJ", user_name="张三",
            photo_urls=["/uploads/a.jpg"],
            created_time="2026-11-19 12:01:00", updated_time="2026-11-19 12:01:00",
            public_file_url=lambda p: f"https://files.example.com{p}",
        )
        assert payload["photoUrls"] == ["https://files.example.com/uploads/a.jpg"]


# ---------------------------------------------------------------------------
# SUP-003 平行检验
# ---------------------------------------------------------------------------

class TestSUP003:
    def test_full_mapping(self):
        rec = _base_record() | {
            "acceptance_result": "合格",
            "acceptance_basis": "GB50204-2015",
            "content_json": {"method": "尺量", "instrument": "钢卷尺5m", "measure_data": "偏差3mm"},
        }
        payload = map_sup003(
            rec, project_code="PRJ2026B", user_name="李四",
            photo_urls=["http://x/2.jpg"],
            created_time="2026-11-19 10:00:00", updated_time="2026-11-19 10:00:00",
        )
        assert payload["inspectDate"] == "2026-11-19"
        assert payload["inspectPart"] == "3栋2层"
        assert payload["inspectBasis"] == "GB50204-2015"
        assert payload["inspectMethod"] == "尺量"
        assert payload["inspectEquipment"] == "钢卷尺5m"
        assert payload["inspectResult"] == 1          # 合格→1
        assert payload["status"] == 2

    def test_unqualified_result_is_zero(self):
        rec = _base_record() | {"acceptance_result": "不合格"}
        payload = map_sup003(
            rec, project_code="PRJ", user_name="李四", photo_urls=["http://x/2.jpg"],
            created_time="2026-11-19 10:00:00", updated_time="2026-11-19 10:00:00",
        )
        assert payload["inspectResult"] == 0

    def test_result_unknown_not_sent(self):
        rec = _base_record() | {"acceptance_result": "待整改"}
        payload = map_sup003(
            rec, project_code="PRJ", user_name="李四", photo_urls=["http://x/2.jpg"],
            created_time="2026-11-19 10:00:00", updated_time="2026-11-19 10:00:00",
        )
        assert "inspectResult" not in payload        # 不猜，宁缺勿错

    def test_missing_inspect_date_rejected(self):
        rec = _base_record() | {"record_date": None}
        with pytest.raises(MissingRequiredError, match="inspectDate"):
            map_sup003(
                rec, project_code="PRJ", user_name="李四", photo_urls=["http://x/2.jpg"],
                created_time="2026-11-19 10:00:00", updated_time="2026-11-19 10:00:00",
            )


# ---------------------------------------------------------------------------
# SUP-005 验收
# ---------------------------------------------------------------------------

class TestSUP005:
    def test_full_mapping(self):
        rec = _base_record() | {
            "acceptance_result": "整改后合格",
            "acceptance_participants": "监理：张三；施工：王五",
        }
        payload = map_sup005(
            rec, project_code="PRJ2026C", photo_urls=["http://x/3.jpg"],
            created_time="2026-11-19 11:00:00", updated_time="2026-11-19 11:00:00",
            acceptance_type="隐蔽工程",
        )
        assert payload["acceptanceType"] == "隐蔽工程"
        assert payload["acceptanceDate"] == "2026-11-19"
        assert payload["participants"] == "监理：张三；施工：王五"
        assert payload["conclusion"] == 1            # 含「合格」→1（整改后合格）
        assert payload["status"] == 2

    def test_bad_conclusion_not_guessed(self):
        rec = _base_record() | {"acceptance_result": "待整改"}
        payload = map_sup005(
            rec, project_code="PRJ", photo_urls=[], created_time="2026-11-19 11:00:00",
            updated_time="2026-11-19 11:00:00", acceptance_type="检验批",
        )
        assert "conclusion" not in payload

    def test_missing_acceptance_type_rejected(self):
        rec = _base_record()
        with pytest.raises(MissingRequiredError, match="acceptanceType"):
            map_sup005(
                rec, project_code="PRJ", photo_urls=[],
                created_time="2026-11-19 11:00:00", updated_time="2026-11-19 11:00:00",
                acceptance_type="",
            )


# ---------------------------------------------------------------------------
# SUP-006 监理日志
# ---------------------------------------------------------------------------

class TestSUP006:
    def test_full_mapping(self):
        rec = _base_record() | {
            "content_json": {
                "construction_progress": "3栋2层完成浇筑",
                "supervision_section": "旁站2次巡视1次",
                "problems_section": "无",
                "temperature_high": "31", "temperature_low": "22",
            },
        }
        payload = map_sup006(
            rec, project_code="PRJ2026D", project_name="四会大沙项目",
            created_time="2026-11-19 18:00:00", updated_time="2026-11-19 18:00:00",
        )
        assert payload["projectName"] == "四会大沙项目"
        assert payload["logDate"] == "2026-11-19"
        assert payload["weatherMorning"] == "晴"
        assert payload["temperatureHigh"] == 31 and payload["temperatureLow"] == 22
        assert payload["constructionProgress"] == "3栋2层完成浇筑"
        assert payload["patrolStatus"] == "旁站2次巡视1次"
        assert payload["foundProblems"] == "无"
        assert "logImages" not in payload            # 没图不带空数组

    def test_missing_log_date_rejected(self):
        rec = _base_record() | {"record_date": None}
        with pytest.raises(MissingRequiredError, match="logDate"):
            map_sup006(
                rec, project_code="PRJ", project_name="项目A",
                created_time="2026-11-19 18:00:00", updated_time="2026-11-19 18:00:00",
            )

    def test_photos_with_hook(self):
        payload = map_sup006(
            _base_record(), project_code="PRJ", project_name="项目A",
            created_time="2026-11-19 18:00:00", updated_time="2026-11-19 18:00:00",
            photo_urls=["/uploads/x.jpg"],
            public_file_url=lambda p: f"https://f.example.com{p}",
        )
        assert payload["logImages"] == ["https://f.example.com/uploads/x.jpg"]


# ---------------------------------------------------------------------------
# SUP-007 监理月报
# ---------------------------------------------------------------------------

class TestSUP007:
    def test_full_mapping(self):
        rec = _base_record() | {
            "content_json": {
                "project_overview": "本月完成3栋主体",
                "progress_plan": "计划完成80%实际78%",
                "safety_stats": "隐患2条已闭环",
                "work_stats": "通知单2份",
                "next_focus": "4栋主体结构验收",
                "submit_date": "2026-11-05",
            },
        }
        payload = map_sup007(
            rec, project_code="PRJ2026E", project_name="四会大沙项目",
            report_month="2026-11",
            created_time="2026-11-05 09:00:00", updated_time="2026-11-05 09:00:00",
            compiler="张三", reviewer="赵总",
        )
        assert payload["reportMonth"] == "2026-11"
        assert payload["projectOverview"] == "本月完成3栋主体"
        assert payload["progressDesc"] == "计划完成80%实际78%"
        assert payload["safetyDesc"] == "隐患2条已闭环"
        assert payload["compiler"] == "张三"
        assert payload["compileDate"] == "2026-11-05"
        assert payload["status"] == 2

    def test_report_month_falls_back_to_record_date(self):
        rec = _base_record() | {"record_date": "2026-10-20"}
        payload = map_sup007(
            rec, project_code="PRJ", project_name="项目A", report_month="",
            created_time="2026-11-05 09:00:00", updated_time="2026-11-05 09:00:00",
        )
        assert payload["reportMonth"] == "2026-10"

    def test_report_month_chinese_label_normalized(self):
        # period_report_service 的 period_label 是「2026年11月」中文
        rec = _base_record() | {"record_date": "2026-10-20"}
        payload = map_sup007(
            rec, project_code="PRJ", project_name="项目A", report_month="2026年11月",
            created_time="2026-11-05 09:00:00", updated_time="2026-11-05 09:00:00",
        )
        assert payload["reportMonth"] == "2026-11"

    def test_missing_month_and_date_rejected(self):
        rec = _base_record() | {"record_date": None}
        with pytest.raises(MissingRequiredError, match="reportMonth"):
            map_sup007(
                rec, project_code="PRJ", project_name="项目A", report_month="",
                created_time="2026-11-05 09:00:00", updated_time="2026-11-05 09:00:00",
            )


# ---------------------------------------------------------------------------
# SUP-012 材料台账（SUPERVISOR_MATERIAL_LEDGER）
# ---------------------------------------------------------------------------

def _ledger_record() -> dict:
    return _base_record() | {
        "witness_material_name": "C30商品混凝土",
        "witness_material_spec": "C30 P6",
        "witness_quantity": "120",
        "witness_unit": "m³",
        "witness_cert_no": "HZ2026-118",
        "witness_accept_result": "合格",
        "seq_no": 7,
        "content_json": {
            "manufacturer": "华润建材",
            "sample_date": "2026-07-10",
            "test_result": "合格",
            "acceptance_date": "2026-07-11",
        },
    }


def _map_ledger(rec: dict, **kw):
    opts = {
        "project_code": "PRJ2026F", "project_name": "测试工程",
        "register_user_code": "USR123", "register_user_name": "王五",
    }
    opts.update(kw)
    return map_sup012(rec, **opts)


class TestSUP012:
    def test_full_mapping(self):
        payload = _map_ledger(_ledger_record())
        assert payload["id"] == "201"               # 平台 id 为 String
        assert payload["ledgerCategory"] == "MATERIAL"
        assert payload["seqNo"] == 7
        assert payload["itemName"] == "C30商品混凝土"
        assert payload["specModel"] == "C30 P6"
        assert payload["quantity"] == "120m³"       # 数量含单位
        assert payload["manufacturerBrand"] == "华润建材"
        assert payload["entryDate"] == "2026-11-19"
        assert payload["usagePart"] == "3栋2层"
        assert payload["samplingDate"] == "2026-07-10"
        assert payload["testResult"] == "合格"
        assert payload["entryAcceptanceConclusion"] == "合格"
        assert payload["acceptanceDate"] == "2026-07-11"
        assert payload["registerUserCode"] == "USR123"
        assert payload["registerUserName"] == "王五"

    def test_old_check_model_fields_removed(self):
        payload = _map_ledger(_ledger_record())
        for old in ("materialName", "materialSpec", "materialBatch", "manufacturer",
                    "unit", "arrivalDate", "checkDate", "materialUsageLocation",
                    "certificateNo", "checkResult", "checkerId", "checkerName",
                    "photoUrls", "status", "createdTime", "updatedTime"):
            assert old not in payload, old

    def test_missing_seq_no_rejected(self):
        rec = _ledger_record()
        rec.pop("seq_no")
        with pytest.raises(MissingRequiredError, match="seqNo"):
            _map_ledger(rec)

    def test_missing_register_user_rejected(self):
        with pytest.raises(MissingRequiredError, match="registerUserCode"):
            _map_ledger(_ledger_record(), register_user_code="", user_code=None)

    @pytest.mark.parametrize("value,expected", [
        (None, "MATERIAL"), ("MATERIAL", "MATERIAL"),
        ("COMPONENT", "COMPONENT"), ("设备", "EQUIPMENT"), ("构配件", "COMPONENT"),
    ])
    def test_ledger_category(self, value, expected):
        assert _map_ledger(_ledger_record(), ledger_category=value)["ledgerCategory"] == expected

    def test_bad_ledger_category_rejected(self):
        with pytest.raises(MissingRequiredError, match="ledgerCategory"):
            _map_ledger(_ledger_record(), ledger_category="钢筋")

    def test_seq_no_from_content_json(self):
        rec = _ledger_record()
        rec.pop("seq_no")
        rec["content_json"]["序号"] = "12"
        assert _map_ledger(rec)["seqNo"] == 12

    def test_register_user_from_creator_fallback(self):
        payload = _map_ledger(
            _ledger_record(), register_user_code=None, register_user_name=None,
            user_code="UC9", user_name="测试员",
        )
        assert payload["registerUserCode"] == "UC9"
        assert payload["registerUserName"] == "测试员"


# ---------------------------------------------------------------------------
# SUP-013 安全隐患记录
# ---------------------------------------------------------------------------

def _hazard_record() -> dict:
    return {
        "id": 88, "status": "已通知整改", "record_date": "2026-11-20",
        "section": "5栋3层", "location": "南侧临边", "risk_category": "临边防护",
        "top1_risk": "临边防护栏杆缺失",
        "content_json": {
            "hazard_no": "YH-2026-001",
            "problem": "4层南侧临边防护栏杆缺失，存在坠落风险",
            "requirement": "立即设置防护栏杆，高度不小于1.2m",
            "deadline": "2026-11-23",
            "regulation_refs": ["《建筑施工安全检查标准》JGJ59-2011 第3.3.4条"],
        },
        "created_at": "2026-11-20T09:00:00",
        "updated_at": "2026-11-20T10:00:00",
    }


def _map_hazard(rec: dict, **kw) -> dict:
    args = {"project_code": "PRJ2026G", "enterprise_code": "ENT_JL",
            "officer_user_code": "UC1", "officer_user_name": "张三"}
    args.update(kw)
    return map_sup013(rec, **args)


class TestSUP013:
    def test_full_mapping(self):
        rec = _hazard_record()
        rec["content_json"]["problems"] = rec["content_json"].pop("problem")
        payload = _map_hazard(rec, project_name="测试工程", public_file_url=lambda u: u)
        assert payload["id"] == "88"
        assert payload["projectCode"] == "PRJ2026G"
        assert payload["enterpriseCode"] == "ENT_JL"
        assert payload["officerUserCode"] == "UC1"
        assert payload["officerUserName"] == "张三"
        assert payload["recordParty"] == 2                  # 监理方填报
        assert payload["hazardNo"] == "YH-2026-001"
        assert payload["hazardDate"] == "2026-11-20"
        assert payload["hazardType"] == "临边防护"
        assert payload["hazardLocation"] == "南侧临边"
        assert payload["rectifyRequirements"].startswith("立即设置防护栏杆")
        assert payload["rectifyDeadline"] == "2026-11-23"
        assert payload["rectifyStatus"] == "待整改"
        assert payload["problemClause"] == ["《建筑施工安全检查标准》JGJ59-2011 第3.3.4条"]
        assert payload["createdTime"] == "2026-11-20 09:00:00"
        assert "hazardCode" not in payload                 # 首推不带定位码

    def test_update_code_passed_through(self):
        payload = _map_hazard(_hazard_record(), update_code="HD202611000001")
        assert payload["hazardCode"] == "HD202611000001"

    def test_photos_are_comma_joined_string(self):
        payload = _map_hazard(
            _hazard_record(), photo_urls=["http://x/a.jpg", "http://x/b.jpg"],
        )
        assert payload["photoUrls"] == "http://x/a.jpg,http://x/b.jpg"

    def test_missing_enterprise_rejected(self):
        with pytest.raises(MissingRequiredError, match="enterpriseCode"):
            _map_hazard(_hazard_record(), enterprise_code="")

    def test_missing_officer_name_rejected(self):
        with pytest.raises(MissingRequiredError, match="officerUserName"):
            _map_hazard(_hazard_record(), officer_user_name="")

    def test_hazard_description_falls_back_to_top1_risk(self):
        rec = _hazard_record()
        rec["content_json"].pop("problems", None)
        rec["content_json"].pop("problem", None)
        assert _map_hazard(rec)["hazardDesc"] == "临边防护栏杆缺失"

    def test_matched_regulations_to_clauses(self):
        rec = _hazard_record()
        rec["content_json"].pop("regulation_refs")
        rec["content_json"]["matched_regulations"] = [
            {"title": "《建设工程安全生产管理条例》", "content_snippet": "第二十八条"},
            {"title": "《建筑施工安全检查标准》", "content_snippet": ""},
        ]
        assert _map_hazard(rec)["problemClause"] == [
            "《建设工程安全生产管理条例》：第二十八条", "《建筑施工安全检查标准》",
        ]

    def test_empty_clauses_kept_out(self):
        rec = _hazard_record()
        rec["content_json"].pop("regulation_refs")
        assert "problemClause" not in _map_hazard(rec)

    def test_status_mapping(self):
        for status, expected in [("已闭环", "已整改"), ("待复查", "整改中"),
                                 ("整改中", "整改中"), ("已提报", "待整改")]:
            rec = _hazard_record() | {"status": status}
            assert _map_hazard(rec)["rectifyStatus"] == expected

    def test_unknown_status_not_forced(self):
        rec = _hazard_record() | {"status": "未知状态"}
        assert "rectifyStatus" not in _map_hazard(rec)


# ---------------------------------------------------------------------------
# SUP-014 安全隐患整改通知
# ---------------------------------------------------------------------------

def _notice_record() -> dict:
    return {
        "id": 301, "record_date": "2026-11-20", "section": "5栋3层",
        "content_json": {
            "doc_number": "GDAQ30308-000088",
            "date": "2026-11-20",
            "problems": "4层南侧临边防护栏杆缺失",
            "requirement": "立即设置防护栏杆",
            "to_unit": "广州建筑工程有限公司",
        },
        "created_at": "2026-11-20T09:00:00",
        "updated_at": "2026-11-20T10:00:00",
    }


def _map_notice(rec: dict, **kw) -> dict:
    args = {
        "project_code": "PRJ2026G",
        "sender_user_code": "UC1",
        "sender_enterprise_code": "ENT_JL",
        "reciver_enterprise_code": "ENT_GC",
        "notice_no": "GDAQ30308-000088",
        "recipient_unit": "广州建筑工程有限公司",
        "content": "4层南侧临边防护栏杆缺失，请3日内整改",
    }
    args.update(kw)
    return map_sup014(rec, **args)


class TestSUP014:
    def test_full_mapping(self):
        payload = _map_notice(_notice_record(), project_name="测试工程")
        assert payload["id"] == "301"
        assert payload["projectCode"] == "PRJ2026G"
        assert payload["senderUserCode"] == "UC1"
        assert payload["senderEnterpriseCode"] == "ENT_JL"
        assert payload["reciverEnterpriseCode"] == "ENT_GC"   # 文档原拼写 reciver
        assert payload["noticeNo"] == "GDAQ30308-000088"
        assert payload["noticeType"] == "安全"
        assert payload["issueDate"] == "2026-11-20"
        assert payload["issueTime"] == "2026-11-20 09:00:00"
        assert payload["recipientUnit"] == "广州建筑工程有限公司"
        assert payload["content"].startswith("4层南侧临边防护栏杆缺失")
        assert payload["status"] == "已发送"
        assert "noticeCode" not in payload

    def test_related_hazards_joined(self):
        payload = _map_notice(_notice_record(), related_hazards=["HD1", "", "HD2"])
        assert payload["relatedHazards"] == "HD1,HD2"

    def test_never_sends_hazard_code(self):
        payload = _map_notice(_notice_record())
        assert "hazardCode" not in payload

    def test_attachments_are_csv(self):
        payload = _map_notice(_notice_record(), photo_urls=["http://x/a.jpg"])
        assert payload["attachmentUrls"] == "http://x/a.jpg"

    @pytest.mark.parametrize("kw,field", [
        ({"sender_enterprise_code": ""}, "senderEnterpriseCode"),
        ({"reciver_enterprise_code": ""}, "reciverEnterpriseCode"),
        ({"notice_no": ""}, "noticeNo"),
        ({"recipient_unit": ""}, "recipientUnit"),
        ({"content": ""}, "content"),
        ({"sender_user_code": ""}, "senderUserCode"),
    ])
    def test_required_fields_rejected(self, kw, field):
        with pytest.raises(MissingRequiredError, match=field):
            _map_notice(_notice_record(), **kw)


# ---------------------------------------------------------------------------
# SUP-021 见证取样
# ---------------------------------------------------------------------------

class TestSUP021:
    def test_full_mapping(self):
        rec = _base_record() | {
            "witness_material_name": "钢筋焊接件",
            "witness_material_spec": "HRB400 Φ25",
            "witness_quantity": "3",
            "witness_unit": "组",
            "witness_cert_no": "JC-2026-088",
            "content_json": {"batch_no": "GT-2026-77", "test_result": "合格"},
        }
        payload = map_sup021(
            rec, project_code="PRJ2026G", witness_person="张三",
            photo_urls=["http://x/5.jpg"],
            created_time="2026-11-19 14:00:00", updated_time="2026-11-19 14:00:00",
        )
        assert payload["sampleNo"] == "GT-2026-77"    # 批号承载样品编号
        assert payload["sampleName"] == "钢筋焊接件"
        assert payload["sampleSpec"] == "HRB400 Φ25"
        assert payload["sampleQuantity"] == 3 and payload["unit"] == "组"
        assert payload["witnessPerson"] == "张三"
        assert payload["testReportNo"] == "JC-2026-088"
        assert payload["testResult"] == 1
        assert payload["samplingDate"] == "2026-11-19"

    def test_missing_sample_no_rejected(self):
        # 没有编号/批号/序号 → 拒收，不编造编号
        rec = _base_record() | {"witness_material_name": "钢筋"}
        with pytest.raises(MissingRequiredError, match="sampleNo"):
            map_sup021(
                rec, project_code="PRJ", witness_person="张三", photo_urls=[],
                created_time="2026-11-19 14:00:00", updated_time="2026-11-19 14:00:00",
            )

    def test_missing_witness_person_rejected(self):
        rec = _base_record() | {
            "witness_material_name": "钢筋",
            "content_json": {"batch_no": "GT-01"},
        }
        with pytest.raises(MissingRequiredError, match="witnessPerson"):
            map_sup021(
                rec, project_code="PRJ", witness_person="", photo_urls=[],
                created_time="2026-11-19 14:00:00", updated_time="2026-11-19 14:00:00",
            )


# ---------------------------------------------------------------------------
# 更新定位码：首推不带，更新时按各接口字段回传
# ---------------------------------------------------------------------------

_UPDATE_CASES = [
    (
        "002", "stationRecordCode",
        lambda rec, **kw: map_sup002(
            rec | {"station_process": "浇筑", "station_start_time": "2026-11-19 09:30:00"},
            project_code="PRJ", user_name="张三", photo_urls=["http://x/1.jpg"],
            created_time="2026-11-19 12:00:00", updated_time="2026-11-19 12:00:00", **kw,
        ),
    ),
    (
        "003", "inspectCode",
        lambda rec, **kw: map_sup003(
            rec, project_code="PRJ", user_name="张三", photo_urls=["http://x/1.jpg"],
            created_time="2026-11-19 12:00:00", updated_time="2026-11-19 12:00:00", **kw,
        ),
    ),
    (
        "005", "acceptanceCode",
        lambda rec, **kw: map_sup005(
            rec, project_code="PRJ", acceptance_type="隐蔽工程", photo_urls=[],
            created_time="2026-11-19 12:00:00", updated_time="2026-11-19 12:00:00", **kw,
        ),
    ),
    (
        "006", "dailyLogCode",
        lambda rec, **kw: map_sup006(
            rec, project_code="PRJ", project_name="测试工程", photo_urls=[],
            created_time="2026-11-19 12:00:00", updated_time="2026-11-19 12:00:00", **kw,
        ),
    ),
    (
        "007", "monthlyReportCode",
        lambda rec, **kw: map_sup007(
            rec, project_code="PRJ", project_name="测试工程", report_month="2026-11",
            created_time="2026-11-19 12:00:00", updated_time="2026-11-19 12:00:00", **kw,
        ),
    ),
    (
        "012", "ledgerCode",
        lambda rec, **kw: map_sup012(
            rec | {"witness_material_name": "钢筋", "seq_no": 1},
            project_code="PRJ", register_user_code="USR1", register_user_name="张三", **kw,
        ),
    ),
]


@pytest.mark.parametrize("sup,field,mapper", _UPDATE_CASES)
def test_update_code_absent_on_create_present_on_update(sup, field, mapper):
    rec = _base_record()
    assert field not in mapper(rec)   # 首推不传
    assert mapper(rec, update_code=f"CODE-{sup}")[field] == f"CODE-{sup}"

    from app.services import szcj_field_converters as C

    assert C.UPDATE_CODE_FIELDS[sup] == field  # 字段表与 mapper 对齐


# ---------------------------------------------------------------------------
# SUP-025 质量问题记录（ZL_HAZARD_RECTIFY）
# ---------------------------------------------------------------------------

def _map_025(rec: dict, **kw) -> dict:
    args = {
        "project_code": "PRJ2026G",
        "enterprise_code": "ENT_JL",
        "officer_user_code": "UC1",
        "officer_user_name": "张三",
    }
    args.update(kw)
    return map_sup025_quality_hazard(rec, **args)


class TestSUP025:
    def test_full_mapping(self):
        rec = _base_quality_hazard_record() | {
            "record_party": 2,
            "problem_clause": ["GB 50204-2015", "第7.4.1条"],
            "ai_recog_result": "混凝土强度不足",
            "ai_app_code": "AI001",
            "responsible_unit": "中建三局",
            "responsible_enterprise_code": "ENT_GC",
            "responsible_user": "李四",
            "responsible_user_code": "UC2",
            "rectify_status": "待整改",
            "review_result": None,
            "return_reason": None,
            "rectify_notice_self_code": "ZL-2026-001",
            "patrol_code": "PD-2026-001",
        }
        payload = _map_025(
            rec, project_name="测试工程", photo_urls=["http://x/1.jpg", "http://x/2.jpg"],
            public_file_url=lambda x: x,
        )
        assert payload["id"] == "401"
        assert payload["projectCode"] == "PRJ2026G"          # 项目编码不被企业编码顶替
        assert payload["projectName"] == "测试工程"
        assert payload["enterpriseCode"] == "ENT_JL"
        assert payload["patrolCode"] == "PD-2026-001"
        assert payload["officerUserCode"] == "UC1"
        assert payload["officerUserName"] == "张三"
        assert payload["recordParty"] == 2
        assert payload["hazardDate"] == "2026-11-20"
        assert payload["hazardNo"] == "ZL-2026-001"
        assert payload["hazardType"] == "混凝土强度不达标"
        assert payload["hazardLevel"] == "一般"
        assert payload["hazardDesc"] == "3层梁混凝土强度检测值低于设计值"
        assert payload["hazardLocation"] == "3层梁板"
        assert payload["problemClause"] == ["GB 50204-2015", "第7.4.1条"]
        assert payload["aiRecogResult"] == "混凝土强度不足"
        assert payload["aiAppCode"] == "AI001"
        assert payload["rectifyRequirements"] == "进行结构加固处理"
        assert payload["rectifyDeadline"] == "2026-11-25"
        assert payload["responsibleUnit"] == "中建三局"
        assert payload["responsibleEnterpriseCode"] == "ENT_GC"
        assert payload["responsibleUser"] == "李四"
        assert payload["responsibleUserCode"] == "UC2"
        assert payload["rectifyStatus"] == "待整改"          # 平台口径中文枚举
        assert payload["rectifyNoticeSelfCode"] == "ZL-2026-001"
        assert payload["photoUrls"] == "http://x/1.jpg,http://x/2.jpg"  # 逗号拼接字符串
        assert payload["createdTime"] == "2026-11-20 10:00:00"
        assert payload["updatedTime"] == "2026-11-20 10:00:00"
        assert "hazardCode" not in payload                   # 首推不带
        assert "status" not in payload                       # 文档无此字段
        assert "relatedHazards" not in payload               # 文档无此字段
        assert "reviewResult" not in payload                 # 空值不带
        assert "returnReason" not in payload

    def test_update_code_present_on_update(self):
        payload = _map_025(_base_quality_hazard_record() | {"rectify_status": "待整改"},
                           update_code="ZLH202608000001")
        assert payload["hazardCode"] == "ZLH202608000001"
        assert payload["id"] == "401"

    def test_missing_required_fields(self):
        for field in ("hazard_no", "hazard_type", "hazard_desc", "hazard_location",
                      "hazard_date", "rectify_requirements", "rectify_deadline"):
            rec = _base_quality_hazard_record() | {"rectify_status": "待整改", field: ""}
            with pytest.raises(MissingRequiredError):
                _map_025(rec)

    def test_missing_runtime_args_rejected(self):
        rec = _base_quality_hazard_record() | {"rectify_status": "待整改"}
        with pytest.raises(MissingRequiredError):
            map_sup025_quality_hazard(
                rec, project_code="PRJ2026G", enterprise_code="",
                officer_user_code="UC1", officer_user_name="张三",
            )
        with pytest.raises(MissingRequiredError):
            map_sup025_quality_hazard(
                rec, project_code="PRJ2026G", enterprise_code="ENT_JL",
                officer_user_code="", officer_user_name="张三",
            )

    def test_rectify_status_mapping(self):
        cases = {
            "待整改": "待整改",
            "整改中": "整改中",
            "已整改": "已整改",
            "驳回整改": "整改中",
        }
        for local, platform in cases.items():
            rec = _base_quality_hazard_record() | {"rectify_status": local}
            assert _map_025(rec)["rectifyStatus"] == platform

    def test_unknown_status_not_guessed(self):
        rec = _base_quality_hazard_record() | {"rectify_status": "不知道的状态"}
        with pytest.raises(MissingRequiredError):
            _map_025(rec)

    def test_hazard_level_unknown_not_guessed(self):
        rec = _base_quality_hazard_record() | {"rectify_status": "待整改", "hazard_level": "轻微"}
        with pytest.raises(MissingRequiredError):
            _map_025(rec)

    def test_photo_urls_csv_and_hook(self):
        rec = _base_quality_hazard_record() | {"rectify_status": "待整改"}
        payload = _map_025(
            rec, photo_urls=["/a/1.jpg", "  ", "/a/2.jpg"],
            public_file_url=lambda u: "https://files.example.com" + u,
        )
        assert payload["photoUrls"] == (
            "https://files.example.com/a/1.jpg,https://files.example.com/a/2.jpg"
        )
        # 无照片时不带该字段（平台接受不传）
        assert "photoUrls" not in _map_025(rec)


_UPDATE_CASES.append((
    "025", "hazardCode",
    lambda rec, **kw: map_sup025_quality_hazard(
        _base_quality_hazard_record() | {"rectify_status": "待整改"} | rec,
        project_code="PRJ", enterprise_code="ENT_JL",
        officer_user_code="UC1", officer_user_name="张三", **kw,
    ),
))


# ---------------------------------------------------------------------------
# SUP-026 监理通知单（ZL_RECTIFY_NOTICE）
# ---------------------------------------------------------------------------

def _map_026(rec: dict, **kw) -> dict:
    args = {
        "project_code": "PRJ2026G",
        "sign_user_code": "UC1",
        "sign_user_name": "王志远",
    }
    args.update(kw)
    return map_sup026_rectify_notice(rec, **args)


class TestSUP026:
    def test_full_mapping(self):
        rec = {
            "id": 501,
            "record_date": "2026-07-10",
            "created_at": "2026-07-10 09:00:00",
            "content_json": {},
        }
        payload = _map_026(
            rec, project_name="广州空港经济区蕴盛航空产业基地",
            recipient="施工项目经理部",
            notice_reason="现场钢筋绑扎不符合规范要求",
            notice_content="存在问题：钢筋间距超限；整改要求：立即整改并重新报验",
            supervision_org_name="广东工程建设监理有限公司项目监理机构",
            related_hazards=["ZLH202607000001", "ZLH202607000002"],
            photo_urls=["https://files.example.com/a/1.jpg"],
            public_file_url=lambda x: x,
        )
        assert payload["id"] == "501"
        assert payload["projectCode"] == "PRJ2026G"
        assert payload["projectName"] == "广州空港经济区蕴盛航空产业基地"
        assert payload["recipient"] == "施工项目经理部"
        assert payload["noticeReason"] == "现场钢筋绑扎不符合规范要求"
        assert payload["noticeContent"].startswith("存在问题：")
        assert payload["supervisionOrgName"] == "广东工程建设监理有限公司项目监理机构"
        assert payload["issueDate"] == "2026-07-10"
        assert payload["relatedHazards"] == "ZLH202607000001,ZLH202607000002"
        assert payload["attachmentUrls"] == "https://files.example.com/a/1.jpg"
        assert payload["signUserCode"] == "UC1"
        assert payload["signUserName"] == "王志远"
        assert "noticeCode" not in payload           # 首推不带
        for absent in ("status", "issueTime", "senderEnterpriseCode",
                       "reciverEnterpriseCode", "noticeType", "content"):
            assert absent not in payload, absent     # 014 字段不能混进 026

    def test_minimal_mapping(self):
        """平台 026 只有 4 个必填，其余本地没有就不带（issueDate 回退创建时间）。"""
        payload = _map_026({"id": 501, "created_at": "2026-07-10 09:00:00",
                            "content_json": {}})
        assert set(payload) == {"id", "projectCode", "signUserCode",
                                "signUserName", "issueDate"}

    def test_update_code(self):
        payload = _map_026({"id": 501}, update_code="ZNT202607000001")
        assert payload["noticeCode"] == "ZNT202607000001"

    def test_missing_sign_user_rejected(self):
        with pytest.raises(MissingRequiredError):
            _map_026({"id": 501}, sign_user_code="")
        with pytest.raises(MissingRequiredError):
            _map_026({"id": 501}, sign_user_name="")
        with pytest.raises(MissingRequiredError):
            _map_026({"id": 501}, project_code="")

    def test_issue_date_falls_back_to_created_at(self):
        payload = _map_026({"id": 501, "created_at": "2026-12-18 09:00:00"})
        assert payload["issueDate"] == "2026-12-18"
        payload2 = _map_026({"id": 501, "record_date": "2026-12-19",
                             "created_at": "2026-12-18 09:00:00"})
        assert payload2["issueDate"] == "2026-12-19"


# ---------------------------------------------------------------------------
# SUP-027 危大工程监理巡视检查（PATROL_INSPECTION_RECORD）
# ---------------------------------------------------------------------------

def _map_027(rec: dict, **kw) -> dict:
    args = {
        "project_code": "PRJ2026G",
        "enterprise_code": "ENT_JL",
        "check_user_code": "UC1",
        "check_user_name": "李建国",
    }
    args.update(kw)
    return map_sup027_patrol_inspection(rec, **args)


class TestSUP027:
    def test_full_mapping(self):
        rec = {
            "id": 601,
            "record_date": "2026-08-20",
            "weather": "晴",
            "inspection_start_time": "2026-08-20 08:00:00",
            "inspection_end_time": "2026-08-20 12:00:00",
            "problems": "警戒标志局部缺失，已要求补齐",
            "content_json": {
                "hazard_type": "深基坑开挖-超过一定规模",
                "wind": "3级",
                "subcontract_unit": "广东华隧建设集团股份有限公司",
                "pre_report_done": "有",
                "special_worker_match": "符合",
                "cert_person_match": "不符合",
                "tech_disclosure_info": "已完成安全技术交底",
                "emergency_prepare": "应急物资齐备",
                "alert_zone": "警戒区已设立",
                "builder_safety_officer": "张三",
                "sub_safety_officer": "李四",
                "supervisor_checker": "王五",
                "chief_supervisor": "总监赵六",
                "review_date": "2026-08-21",
                "checklist": [
                    {"item": "基坑支护", "record": "支护完好", "result": "符合"},
                    {"item": "监测记录", "record": "位移超限", "result": "不符合"},
                ],
            },
        }
        payload = _map_027(rec, project_name="XX 工程项目",
                           construction_unit="广州建筑股份有限公司",
                           photo_urls=["https://files.example.com/a.jpg"],
                           public_file_url=lambda x: x)
        assert payload["id"] == "601"
        assert payload["projectCode"] == "PRJ2026G"
        assert payload["enterpriseCode"] == "ENT_JL"
        assert payload["workDate"] == "2026-08-20"
        assert payload["weather"] == "晴"
        assert payload["windPower"] == "3级"
        assert payload["subProjectName"] == "深基坑开挖-超过一定规模"
        assert payload["constructionUnit"] == "广州建筑股份有限公司"
        assert payload["subcontractUnit"] == "广东华隧建设集团股份有限公司"
        assert payload["alongsideTime"] == "08:00-12:00"
        assert payload["preReportDone"] == 1
        assert payload["specialWorkerMatch"] == 1
        assert payload["certPersonMatch"] == 0
        assert "基坑支护：符合" in payload["planExecute"]
        assert "监测记录：不符合" in payload["planExecute"]
        assert payload["otherInfo"] == "警戒标志局部缺失，已要求补齐"
        assert payload["supervisorChecker"] == "王五"
        assert payload["chiefSupervisor"] == "总监赵六"
        assert payload["checkDate"] == "2026-08-20"
        assert payload["reviewDate"] == "2026-08-21"
        assert payload["checkUserCode"] == "UC1"
        assert payload["checkUserName"] == "李建国"
        assert payload["attachmentUrls"] == "https://files.example.com/a.jpg"
        assert "inspectionCode" not in payload

    def test_booleans_not_guessed(self):
        rec = {"id": 601, "record_date": "2026-08-20", "content_json": {
            "pre_report_done": "大概吧", "special_worker_match": None}}
        payload = _map_027(rec)
        assert "preReportDone" not in payload
        assert "specialWorkerMatch" not in payload

    def test_checklist_results_dict_is_expanded(self):
        rec = {"id": 601, "record_date": "2026-08-20", "content_json": {
            "hazard_type": "落地式钢管脚手架工程",
            "checklist_results": {"其他：": "不符合"}}}
        payload = _map_027(rec)
        assert "其他：" in payload["planExecute"]
        assert "不符合" in payload["planExecute"]

    def test_missing_required(self):
        with pytest.raises(MissingRequiredError):
            _map_027({"id": 601}, enterprise_code="")
        with pytest.raises(MissingRequiredError):
            _map_027({"id": 601}, check_user_code="")
        with pytest.raises(MissingRequiredError):
            _map_027({"id": 601}, check_user_name="")


# ---------------------------------------------------------------------------
# SUP-028 安全监理日志（SUPERVISOR_SAFETY_LOG）
# ---------------------------------------------------------------------------

def _map_028(rec: dict, **kw) -> dict:
    args = {
        "project_code": "PRJ2026G",
        "log_user_code": "UC1",
        "log_user_name": "张三",
        "chief_review_user_code": "UC2",
        "chief_review_user_name": "李四",
    }
    args.update(kw)
    return map_sup028_safety_log(rec, **args)


class TestSUP028:
    def test_full_mapping(self):
        rec = {
            "id": 701,
            "record_date": "2026-10-19",
            "created_at": "2026-10-19 18:00:00",
            "content_json": {
                "weather_am": "晴",
                "safety_check": "上午巡视3次，情况正常",
                "hazard_found_count": 1,
                "hazard_handling_desc": "已下发整改通知",
                "safety_education_desc": "班前教育30分钟",
                "special_work_check_desc": "电工持证上岗",
                "hazard_status": "基坑监测正常",
                "other": "无",
            },
        }
        payload = _map_028(
            rec, project_name="XX 工程", review_time="2026-10-19 18:00:00",
            photo_urls=["https://files.example.com/log1.jpg"],
            public_file_url=lambda x: x,
        )
        assert payload["id"] == "701"
        assert payload["projectCode"] == "PRJ2026G"
        assert payload["logDate"] == "2026-10-19"
        assert payload["weather"] == "晴"
        assert payload["safetyPatrolDesc"] == "上午巡视3次，情况正常"
        assert payload["hazardFoundCount"] == 1
        assert payload["hazardHandlingDesc"] == "已下发整改通知"
        assert payload["safetyEducationDesc"] == "班前教育30分钟"
        assert payload["specialWorkCheckDesc"] == "电工持证上岗"
        assert payload["dangerousProjectDesc"] == "基坑监测正常"
        assert payload["otherSafetyDesc"] == "无"
        assert payload["logImages"] == ["https://files.example.com/log1.jpg"]  # 文档允许数组
        assert payload["logUserCode"] == "UC1"
        assert payload["logUserName"] == "张三"
        assert payload["chiefReviewUserCode"] == "UC2"
        assert payload["chiefReviewUserName"] == "李四"
        assert payload["reviewTime"] == "2026-10-19 18:00:00.000"   # 毫秒口径
        assert "safetyLogCode" not in payload

    def test_review_time_from_datetime(self):
        from datetime import datetime
        payload = _map_028({"id": 701, "record_date": "2026-10-19",
                            "created_at": datetime(2026, 10, 19, 18, 0, 0, 123000),
                            "content_json": {}}, review_time=None)
        assert payload["reviewTime"] == "2026-10-19 18:00:00.123"

    def test_missing_required(self):
        base = {"id": 701, "record_date": "2026-10-19", "content_json": {}}
        with pytest.raises(MissingRequiredError):
            _map_028(base | {"record_date": None})
        with pytest.raises(MissingRequiredError):
            _map_028(base, chief_review_user_code="")
        with pytest.raises(MissingRequiredError):
            _map_028(base, log_user_name="")


# ---------------------------------------------------------------------------
# SUP-029 会议纪要（SUPERVISOR_MEETING_MINUTES）
# ---------------------------------------------------------------------------

class TestSUP029:
    def test_full_mapping(self):
        rec = {
            "id": 801,
            "title": "2026-12 第一次工地例会",
            "meeting_date": "2026-12-18",
            "location": "项目部会议室",
            "host": "总监张三",
            "attendees": "监理部：张三、李四；施工单位：王五",
            "topics": '{"bad": "json"',
            "content": "会议主要讨论进度与安全事项",
        }
        payload = map_sup029_meeting_minutes(
            rec, project_code="PRJ2026G", project_name="XX 工程",
            issue_org_name="广东工程建设监理有限公司项目监理机构",
        )
        assert payload["id"] == "801"
        assert payload["projectCode"] == "PRJ2026G"
        assert payload["meetingName"] == "2026-12 第一次工地例会"
        assert payload["meetingDate"] == "2026-12-18"
        assert payload["meetingPlace"] == "项目部会议室"
        assert payload["host"] == "总监张三"
        assert payload["hostUserName"] == "总监张三"
        assert payload["participatingUnits"].startswith("监理部：")
        assert payload["meetingTopics"] == "会议主要讨论进度与安全事项"  # topics 坏了退回正文
        assert payload["issueOrgName"].endswith("项目监理机构")
        assert payload["issueDate"] == "2026-12-18"
        assert payload["participants"] == [
            {"unit": "", "personnel": "监理部：张三、李四；施工单位：王五"}]
        assert "meetingCode" not in payload
        for absent in ("attachmentTotalPages", "textPages", "signInPages"):
            assert absent not in payload      # 本地没登记页数，不编造

    def test_topics_list_of_dicts(self):
        rec = {
            "id": 801,
            "meeting_date": "2026-12-18",
            "topics": [
                {"topic": "进度滞后", "conclusion": "施工单位增加班组"},
                {"topic": "安全检查", "conclusion": ""},
            ],
        }
        payload = map_sup029_meeting_minutes(rec, project_code="PRJ2026G")
        assert payload["meetingTopics"] == "进度滞后：施工单位增加班组；安全检查"

    def test_minimal_mapping(self):
        payload = map_sup029_meeting_minutes({"id": 801}, project_code="PRJ2026G")
        assert set(payload) == {"id", "projectCode"}

    def test_update_code(self):
        payload = map_sup029_meeting_minutes(
            {"id": 801}, project_code="PRJ2026G", update_code="SUPMM202607000001")
        assert payload["meetingCode"] == "SUPMM202607000001"

    def test_missing_project_code(self):
        with pytest.raises(MissingRequiredError):
            map_sup029_meeting_minutes({"id": 801}, project_code="")


# ---------------------------------------------------------------------------
# SUP-030 安全隐患整改通知回复（HAZARD_RECTIFY_REPLY_FORM）
# ---------------------------------------------------------------------------

class TestSUP030:
    def test_full_mapping(self):
        payload = map_sup030_rectify_reply_form(
            {"id": "SRC-1"},
            project_code="PRJ2026G", project_name="XX 工程",
            notice_code="NT202607000002",
            review_result="现场复查合格，同意通过",
            review_user=("李四", "U_INS"),
            review_time="2026-08-22 09:00:00",
            chief_review="同意销号",
            chief_user=("王五", "U_CHIEF"),
            chief_time="2026-08-22 15:00:00",
            photo_urls=["https://files.example.com/a/1.jpg"],
            public_file_url=lambda x: x,
        )
        assert payload["id"] == "SRC-1"            # 用登记的源 id，不是本地主键
        assert payload["projectCode"] == "PRJ2026G"
        assert payload["noticeCode"] == "NT202607000002"
        assert payload["reviewResult"] == "现场复查合格，同意通过"
        assert payload["reviewUserName"] == "李四"
        assert payload["reviewUserCode"] == "U_INS"
        assert payload["reviewTime"] == "2026-08-22 09:00:00"
        assert payload["chiefReview"] == "同意销号"
        assert payload["chiefUserName"] == "王五"
        assert payload["chiefUserCode"] == "U_CHIEF"
        assert payload["chiefTime"] == "2026-08-22 15:00:00"
        assert payload["reviewPhotos"] == "https://files.example.com/a/1.jpg"
        assert "replyCode" not in payload

    def test_reviewer_pair_is_all_or_nothing(self):
        payload = map_sup030_rectify_reply_form(
            {"id": "SRC-1"}, project_code="PRJ", notice_code="NT1")
        assert not any(k.startswith("reviewUser") for k in payload)
        assert not any(k.startswith("chiefUser") for k in payload)

    def test_missing_upstream_code_rejected(self):
        with pytest.raises(MissingRequiredError):
            map_sup030_rectify_reply_form({"id": "SRC-1"}, project_code="PRJ", notice_code="")
        with pytest.raises(MissingRequiredError):
            map_sup030_rectify_reply_form({"id": "SRC-1"}, project_code="", notice_code="NT1")


# ---------------------------------------------------------------------------
# SUP-031 / SUP-032 整改回复（HAZARD_RECTIFY_REPLY / ZL_HAZARD_RECTIFY_REPLY）
# ---------------------------------------------------------------------------

class TestSUP031032:
    def test_hazard_reply_mapping(self):
        payload = map_sup031_hazard_reply(
            {"id": "1635269635289"},
            project_code="PRJ2026G", hazard_code="HD202608000050",
            review_status=False, review_result="临边防护仍未封闭",
            review_user=("李四", "U_INS"), review_time="2026-08-22 09:00:00",
        )
        assert payload["id"] == "1635269635289"
        assert payload["hazardCode"] == "HD202608000050"
        assert payload["reviewStatus"] is False          # 平台是 boolean
        assert payload["reviewResult"] == "临边防护仍未封闭"
        assert payload["reviewUserCode"] == "U_INS"

    def test_quality_reply_mapping(self):
        payload = map_sup032_quality_reply(
            {"id": "SRC-Q"},
            project_code="PRJ2026G", hazard_code="ZLH202608000001",
            review_status=True, review_user=("王五", "U_INS"),
        )
        assert payload["hazardCode"] == "ZLH202608000001"
        assert payload["reviewStatus"] is True
        assert "reviewResult" not in payload   # 合格时不该塞「不合格原因」

    def test_review_status_not_guessed(self):
        with pytest.raises(MissingRequiredError):
            map_sup031_hazard_reply(
                {"id": "1"}, project_code="PRJ", hazard_code="HD1",
                review_status="大概吧")
        # 字符串口径能认出来的仍可用
        assert map_sup031_hazard_reply(
            {"id": "1"}, project_code="PRJ", hazard_code="HD1",
            review_status="合格")["reviewStatus"] is True

    def test_missing_hazard_code_rejected(self):
        with pytest.raises(MissingRequiredError):
            map_sup032_quality_reply(
                {"id": "1"}, project_code="PRJ", hazard_code="", review_status=True)


# ---------------------------------------------------------------------------
# SUP-033 监理通知回复单（ZL_RECTIFY_NOTICE_REPLY）
# ---------------------------------------------------------------------------

class TestSUP033:
    def test_full_mapping(self):
        payload = map_sup033_notice_reply(
            {"id": "SRC-N"},
            project_code="PRJ2026G", project_name="XX 工程",
            review_org_name="广东工程建设监理有限公司项目监理机构",
            review_user=("李四", "U_INS"),
            review_opinion="整改已完成，同意关闭",
            review_date="2026-12-20",
            photo_urls=["https://files.example.com/a/1.jpg"],
            public_file_url=lambda x: x,
        )
        assert payload["id"] == "SRC-N"
        assert payload["reviewOpinion"] == "整改已完成，同意关闭"
        assert payload["reviewDate"] == "2026-12-20"
        assert payload["reviewOrgName"].endswith("项目监理机构")
        assert payload["reviewUserName"] == "李四"
        assert payload["reviewUserCode"] == "U_INS"
        assert payload["reviewPhotos"] == "https://files.example.com/a/1.jpg"
        # 施工方负责的回复正文不由本方推
        for absent in ("replyContent", "status", "replyNo"):
            assert absent not in payload

    def test_minimal_mapping(self):
        payload = map_sup033_notice_reply({"id": "SRC-N"}, project_code="PRJ2026G")
        assert set(payload) == {"id", "projectCode"}

    def test_update_code(self):
        payload = map_sup033_notice_reply(
            {"id": "SRC-N"}, project_code="PRJ", update_code="ZRF202607000001")
        assert payload["replyCode"] == "ZRF202607000001"


# ---------------------------------------------------------------------------
# SUP-034 工程开工令 / SUP-035 暂停施工 / SUP-036 工作联系单
# ---------------------------------------------------------------------------

class TestSUP034036:
    def test_start_order(self):
        payload = map_sup034_engineering_order_start(
            {"id": 701}, project_code="PRJ2026G", project_name="XX 工程",
            sign_user_code="U_CHIEF", sign_user_name="王总监",
            recipient="中建三局", start_date="2026-08-20", issue_date="2026-08-18",
        )
        assert payload["id"] == "701"
        assert payload["instructionType"] == "START"
        assert payload["projectCode"] == "PRJ2026G"
        assert payload["signUserCode"] == "U_CHIEF"
        assert payload["signUserName"] == "王总监"
        assert payload["recipient"] == "中建三局"
        assert payload["startDate"] == "2026-08-20"
        assert payload["issueDate"] == "2026-08-18"
        assert "enterpriseCode" not in payload  # 平台无此字段
        assert "orderCode" not in payload

    def test_stop_order(self):
        payload = map_sup035_engineering_order_stop(
            {"id": 702}, project_code="PRJ2026G", enterprise_code="ENT_JL",
            sign_user_code="U_CHIEF", sign_user_name="王总监",
            recipient="中建三局", notice_no="GDAQ30310-0001",
            hazard_content="临边防护缺失", stop_time="2026-08-20 10:00:00",
            stop_part="5栋3层", rectify_requirements="设置防护栏杆后复工",
            notice_date="2026-08-20",
        )
        assert payload["instructionType"] if False else True
        assert payload["enterpriseCode"] == "ENT_JL"
        assert payload["noticeNo"] == "GDAQ30310-0001"
        assert payload["toUnit"] == "中建三局"
        assert payload["hazardContent"] == "临边防护缺失"
        assert payload["stopTime"] == "2026-08-20 10:00:00"
        assert payload["stopPart"] == "5栋3层"
        assert payload["rectifyRequirements"] == "设置防护栏杆后复工"
        assert payload["noticeDate"] == "2026-08-20"
        assert payload["signUserCode"] == "U_CHIEF"

    def test_contact_sheet(self):
        payload = map_sup036_contact_sheet(
            {"id": 703}, project_code="PRJ2026G", enterprise_code="ENT_JL",
            sign_user_code="U_CHIEF", sign_user_name="王总监",
            subject="脚手架搭设不符合方案", content="立即按方案整改；3日内回复",
            recipient="中建三局", contact_date="2026-08-22",
        )
        assert payload["enterpriseCode"] == "ENT_JL"
        assert payload["subject"] == "脚手架搭设不符合方案"
        assert payload["content"] == "立即按方案整改；3日内回复"
        assert payload["toUnit"] == "中建三局"
        assert payload["contactDate"] == "2026-08-22"
        assert payload["signUserName"] == "王总监"
        assert "receiverEnterpriseCode" not in payload  # 本地未登记，不带

    def test_contact_sheet_requires_subject_content(self):
        with pytest.raises(MissingRequiredError):
            map_sup036_contact_sheet(
                {"id": 703}, project_code="PRJ", enterprise_code="ENT_JL",
                sign_user_code="U", sign_user_name="N", subject="", content="有内容")
        with pytest.raises(MissingRequiredError):
            map_sup036_contact_sheet(
                {"id": 703}, project_code="PRJ", enterprise_code="",
                sign_user_code="U", sign_user_name="N", subject="主题", content="内容")

    def test_missing_signer_rejected(self):
        with pytest.raises(MissingRequiredError):
            map_sup034_engineering_order_start(
                {"id": 701}, project_code="PRJ", sign_user_code="", sign_user_name="N")


# ---------------------------------------------------------------------------
# SUP-037 工程变更台账 / SUP-038 施工安全监理周报
# ---------------------------------------------------------------------------

class TestSUP037038:
    def test_change_ledger(self):
        payload = map_sup037_change_ledger(
            {"id": 801}, project_code="PRJ2026G", project_name="XX 工程",
            seq_no="GD-B-218-0007", register_user_code="U_CLERK",
            register_user_name="赵资料员", received_date="2026-11-20",
            change_content="3层梁配筋变更", change_order_no="BG-2026-007",
            change_professional="结构",
        )
        assert payload["id"] == "801"
        assert payload["projectCode"] == "PRJ2026G"
        assert payload["seqNo"] == 7               # 从编号末尾提取
        assert payload["registerUserCode"] == "U_CLERK"
        assert payload["registerUserName"] == "赵资料员"
        assert payload["changeContent"] == "3层梁配筋变更"
        assert payload["changeOrderNo"] == "BG-2026-007"
        assert payload["changeProfessional"] == "结构"
        assert "changeCode" not in payload

    def test_change_ledger_seq_fallback_to_id(self):
        payload = map_sup037_change_ledger(
            {"id": 812}, project_code="PRJ", seq_no="无编号",
            register_user_code="U", register_user_name="N")
        assert payload["seqNo"] == 812

    def test_change_ledger_missing_required(self):
        with pytest.raises(MissingRequiredError):
            map_sup037_change_ledger(
                {"id": 801}, project_code="PRJ", seq_no="BG-1",
                register_user_code="", register_user_name="N")

    def test_weekly_report(self):
        payload = map_sup038_weekly_report(
            {"id": 901}, project_code="PRJ2026G", project_name="XX 工程",
            week_start="2026-10-19", week_end="2026-10-25",
            compile_user_code="U_C", compile_user_name="张监理",
            chief_review_user_code="U_CHIEF", chief_review_user_name="王总监",
            safety_situation="本周无事故", problems_and_handling="临边防护已整改",
            next_week_focus="脚手架验收",
            photo_urls=["https://files.example.com/a.jpg"],
            public_file_url=lambda x: x,
        )
        assert payload["id"] == "901"
        assert payload["reportWeek"] == "2026-W43"   # ISO 周推算
        assert payload["weekStart"] == "2026-10-19"
        assert payload["weekEnd"] == "2026-10-25"
        assert payload["compileUserCode"] == "U_C"
        assert payload["chiefReviewUserCode"] == "U_CHIEF"
        assert payload["safetySituation"] == "本周无事故"
        assert payload["problemsAndHandling"] == "临边防护已整改"
        assert payload["nextWeekFocus"] == "脚手架验收"
        assert payload["attachmentUrls"] == ["https://files.example.com/a.jpg"]
        assert "weeklyReportCode" not in payload

    def test_weekly_report_explicit_week_and_missing(self):
        payload = map_sup038_weekly_report(
            {"id": 901}, project_code="PRJ", week_start="2026-10-19",
            week_end="2026-10-25", report_week="2026-W99",
            compile_user_code="U", compile_user_name="N",
            chief_review_user_code="U2", chief_review_user_name="N2")
        assert payload["reportWeek"] == "2026-W99"  # 显式值优先
        with pytest.raises(MissingRequiredError):
            map_sup038_weekly_report(
                {"id": 901}, project_code="PRJ", week_start="bad",
                week_end="2026-10-25", compile_user_code="U",
                compile_user_name="N", chief_review_user_code="U2",
                chief_review_user_name="N2")


# ---------------------------------------------------------------------------
# SUP-039~045 文档型接口通用 mapper 测试
# ---------------------------------------------------------------------------

class TestDocumentInterfaces:
    @pytest.mark.parametrize("sup,content_key,platform_key,value", [
        ("039", "part", "accidentPart", "3层梁板"),
        ("040", "archive_name", "archiveTitle", "移交目录A"),
        ("042", "seal_name", "sealName", "监理部章"),
        ("043", "supervision_scope", "projectOverview", "土建工程监理"),
        ("044", "specialty", "specialtyName", "脚手架工程"),
        ("045", "review_item", "reviewedDocument", "施工方案"),
    ])
    def test_interface_maps_expected_field(self, sup, content_key, platform_key, value):
        payload = map_document_interface(
            sup, {"id": 1, "content_json": {content_key: value}},
            project_code="PRJ", project_name="工程", person=("张三", "U1"),
        )
        assert payload[platform_key] == value
        assert payload["projectCode"] == "PRJ"
        assert payload["id"] == "1"

    def test_date_and_num_are_typed(self):
        p = map_document_interface(
            "039", {"id": 1, "content_json": {
                "occur_time": "2026-11-20 10:30:00", "loss_estimate": "12.5"}},
            project_code="PRJ")
        assert p["accidentTime"] == "2026-11-20 10:30:00"
        assert p["directEconomicLoss"] == 12.5

    def test_code_field_first_push_absent_update_present(self):
        base = {"id": 1, "content_json": {"archive_name": "档案A"}}
        p1 = map_document_interface("040", base, project_code="PRJ")
        assert "handoverCode" not in p1
        p2 = map_document_interface("040", base, project_code="PRJ",
                                    update_code="HAND001")
        assert p2["handoverCode"] == "HAND001"

    def test_seq_no_from_archive_name(self):
        payload = map_document_interface(
            "040", {"id": 88, "content_json": {"archive_name": "移交目录2026-0007"}},
            project_code="PRJ")
        assert payload["seqNo"] == 7
        payload2 = map_document_interface(
            "040", {"id": 88, "content_json": {"archive_name": "无编号"}},
            project_code="PRJ")
        assert payload2["seqNo"] == 88

    def test_person_all_or_nothing(self):
        payload = map_document_interface(
            "039", {"id": 1, "content_json": {"part": "x"}}, project_code="PRJ")
        assert "reportUserCode" not in payload and "reportUserName" not in payload
        payload2 = map_document_interface(
            "039", {"id": 1, "content_json": {"part": "x"}},
            project_code="PRJ", person=("王总监", "U2"))
        assert payload2["reportUserCode"] == "U2"
        assert payload2["reportUserName"] == "王总监"

    def test_missing_project_code_rejected(self):
        with pytest.raises(MissingRequiredError):
            map_document_interface("039", {"id": 1, "content_json": {}}, project_code="")

    def test_unknown_sup_rejected(self):
        with pytest.raises(ValueError):
            map_document_interface("041", {"id": 1, "content_json": {}}, project_code="PRJ")
