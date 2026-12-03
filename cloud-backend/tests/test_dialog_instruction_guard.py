
import sys

sys.path.insert(0, "D:/rokid/rokid/cloud-backend")

from app.services import agent_item_plan

EVIDENCE = [{
    "kind": "image",
    "record_date": "2026-10-27",
    "observed_date": "2026-10-27",
    "observed_date_source": "watermark",
    "project": "",
    "location": "沙盛四路等4条道路工程",
    "section": "沙盛四路",
    "watermark_fields": {"section": "沙盛四路", "taken_at": "2026-10-27T16:30:00"},
    "watermark_items": [{"label": "识别文字", "value": "隐蔽工程验收公示牌"}],
}]


def test_dialog_instruction_not_filled_into_form_field():
    plan = agent_item_plan.build_item_plan(
        facts=[{
            "field": "self_check_conclusion",
            "value": "对，这是10月27日下午4点半拍的，按水印内容帮我整理",
            "source": "user_message_model",
        }],
        evidence=EVIDENCE, record_type="验收", record_type_confidence=0.9,
        action_ids=["record_work"],
    )
    fields = plan["items"][0]["fields"]
    assert "self_check_conclusion" not in fields


def test_instruction_turn_keeps_only_named_field_answers():

    plan = agent_item_plan.build_item_plan(
        facts=[
            {"field": "self_check_conclusion",
             "value": "对，这是10月27日下午4点半拍的，按水印内容帮我整理",
             "source": "user_message_model"},
            {"field": "acceptance_type", "value": "隐蔽工程",
             "source": "user_message_model"},
        ],
        evidence=EVIDENCE, record_type="验收", record_type_confidence=0.9,
        action_ids=["record_work"],
        turn={"kind": "instruct", "directives": ["use_watermark"],
              "field_answers": [{"field": "acceptance_type", "value": "隐蔽工程"}]},
    )
    fields = plan["items"][0]["fields"]
    assert "self_check_conclusion" not in fields
    assert fields["acceptance_type"]["value"] == "隐蔽工程"


def test_field_answer_turn_without_facts_still_fills_field():

    plan = agent_item_plan.build_item_plan(
        facts=[{"field": "self_check_conclusion", "value": "符合要求",
                "source": "user_message_model"}],
        evidence=EVIDENCE, record_type="验收", record_type_confidence=0.9,
        action_ids=["record_work"],
        turn={"kind": "field_answer",
              "field_answers": [{"field": "self_check_conclusion", "value": "符合要求"}]},
    )
    fields = plan["items"][0]["fields"]
    assert fields["self_check_conclusion"]["value"] == "符合要求"


def test_short_answer_still_filled():
    plan = agent_item_plan.build_item_plan(
        facts=[{"field": "self_check_conclusion", "value": "符合要求",
                "source": "user_message_model"}],
        evidence=EVIDENCE, record_type="验收", record_type_confidence=0.9,
        action_ids=["record_work"],
    )
    fields = plan["items"][0]["fields"]
    assert fields["self_check_conclusion"]["value"] == "符合要求"


def test_instruction_guard_cases():
    assert agent_item_plan.looks_like_dialog_instruction("对的，按水印整理")
    assert agent_item_plan.looks_like_dialog_instruction("帮我整理一下")
    assert not agent_item_plan.looks_like_dialog_instruction("自检合格")
    assert not agent_item_plan.looks_like_dialog_instruction("监理验收合格")


def test_project_fact_same_as_watermark_does_not_override_identity():
    plan = agent_item_plan.build_item_plan(
        facts=[{"field": "project", "value": "沙盛四路", "source": "user_message_model"}],
        evidence=EVIDENCE, record_type="验收", record_type_confidence=0.9,
        action_ids=["record_work"],
    )
    fields = plan["items"][0]["fields"]
    assert fields["section"]["value"] == "沙盛四路"
    assert fields["record_date"]["value"] == "2026-10-27"
