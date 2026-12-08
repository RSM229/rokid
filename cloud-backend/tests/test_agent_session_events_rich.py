from types import SimpleNamespace

from app.services import agent_session_events


def event(seq, type_, **data):
    return SimpleNamespace(seq=seq, type=type_, data_json=data, turn=1)


def test_rich_history_preserves_tool_pair_and_context():
    events = [
        event(1, "user/message", text="查记录"),
        event(2, "assistant/tool_call", tool="query_work_records",
              tool_call_id="call-1", args={"date": "2026-12-08"}),
        event(3, "tool/result", tool="query_work_records",
              tool_call_id="call-1", result={"items": [1]}),
        event(4, "context/inject", text="【当前运行上下文】日期：2026-12-08",
              snapshot_hash="h1"),
        event(5, "assistant/message", text="完成"),
    ]
    messages = agent_session_events.derive_messages_rich(events)
    assert [item["role"] for item in messages] == [
        "user", "assistant", "tool", "user", "assistant",
    ]
    assert messages[1]["tool_calls"][0]["id"] == "call-1"
    assert messages[1]["tool_calls"][0]["function"]["name"] == "query_work_records"
    assert messages[2]["tool_call_id"] == "call-1"
    assert "items" in messages[2]["content"]
    assert messages[3]["content"].startswith("【当前运行上下文】")


def test_rich_history_pairs_legacy_events_by_seq():
    events = [
        event(10, "assistant/tool_call", tool="query_hazards", args={}),
        event(11, "tool/result", tool="query_hazards", result={"items": []}),
    ]
    messages = agent_session_events.derive_messages_rich(events)
    assert messages[0]["tool_calls"][0]["id"] == "call-10"
    assert messages[1]["tool_call_id"] == "call-10"


def test_rich_history_does_not_truncate_by_default():
    events = [event(i, "user/message", text=f"m{i}") for i in range(1, 71)]
    messages = agent_session_events.derive_messages_rich(events)
    assert len(messages) == 70
    assert messages[0]["content"] == "m1"
    assert messages[-1]["content"] == "m70"


def test_rich_history_compact_checkpoint_role_and_shadowing():
    events = [
        event(1, "user/message", text="旧内容"),
        event(2, "session/compact", summary="checkpoint", checkpoint_id="cmp1",
              shadowed_seqs=[1]),
        event(3, "user/message", text="新内容"),
    ]
    messages = agent_session_events.derive_messages_rich(events)
    assert messages == [
        {"role": "user", "content": "checkpoint"},
        {"role": "user", "content": "新内容"},
    ]


def test_rich_history_legacy_summary_stays_assistant():
    events = [
        event(1, "session/compact", summary="旧摘要", shadowed_seqs=[]),
    ]
    messages = agent_session_events.derive_messages_rich(events)
    assert messages == [{"role": "assistant", "content": "旧摘要"}]
