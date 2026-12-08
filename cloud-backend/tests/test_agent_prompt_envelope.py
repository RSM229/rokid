from datetime import date

from app.services import agent_runtime_prompt


class FakeUser:
    def has_permission(self, _permission: str) -> bool:
        return True


def test_static_system_prompt_has_no_runtime_date():
    text = agent_runtime_prompt._static_system_prompt()
    assert date.today().isoformat() not in text
    assert "{today}" not in text
    assert "今天是" not in text
    assert text == agent_runtime_prompt._static_system_prompt()


def test_runtime_snapshot_hash_changes_only_with_content():
    first = agent_runtime_prompt.runtime_snapshot(today="2026-12-08")
    second = agent_runtime_prompt.runtime_snapshot(today="2026-12-08")
    changed = agent_runtime_prompt.runtime_snapshot(
        today="2026-12-08", research="资料块",
    )
    assert first == second
    assert first != changed
    assert "2026-12-08" in first
    assert "资料块" in changed


def test_stable_tools_include_attachment_tools_without_attachments():
    user = FakeUser()
    stable = agent_runtime_prompt.stable_available_schemas(user)
    names = {item["function"]["name"] for item in stable}
    assert "attachment_describe" in names
    assert "attachment_view_image" in names

    per_turn = agent_runtime_prompt._available_schemas(user, has_attachments=False)
    per_turn_names = {item["function"]["name"] for item in per_turn}
    assert "attachment_describe" not in per_turn_names


def test_prefix_hash_is_deterministic_and_order_sensitive():
    user = FakeUser()
    tools = agent_runtime_prompt.stable_available_schemas(user)
    system = {"role": "system", "content": agent_runtime_prompt._static_system_prompt()}
    first = [system, {"role": "user", "content": "第一条"}]
    second = first + [{"role": "assistant", "content": "回复"}]
    assert agent_runtime_prompt.prefix_hash(first, tools) == agent_runtime_prompt.prefix_hash(first, tools)
    assert second[:len(first)] == first
    assert agent_runtime_prompt.prefix_hash(first, tools) != agent_runtime_prompt.prefix_hash(second, tools)

def test_prompt_v2_appends_snapshot_after_current_user():
    messages = agent_runtime_prompt.build_prompt_messages(
        system_parts=["static system"],
        history=[{"role": "user", "content": "旧"}, {"role": "assistant", "content": "旧回复"}],
        user_content="本轮",
        snapshot_text="【当前运行上下文】日期：2026-12-08",
    )
    assert messages[0] == {"role": "system", "content": "static system"}
    assert messages[1]["content"] == "旧"
    assert messages[2]["content"] == "旧回复"
    assert messages[3]["content"] == "本轮"
    assert messages[4]["content"].startswith("【当前运行上下文】")
