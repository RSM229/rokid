import unittest

from app.services.agent_context_checkpoint import (
    CHECKPOINT_SECTIONS,
    build_messages,
    fallback_checkpoint,
    summarize_checkpoint,
    validate_checkpoint,
)


def valid_summary():
    return "\n".join(f"## {section}\n- 内容" for section in CHECKPOINT_SECTIONS)


SURFACE = [
    {"seq": 1, "role": "user", "source": "user", "text": "把 2026-11-27 的巡视整理成记录"},
    {"seq": 2, "role": "assistant", "source": "agent", "text": "缺少巡视人，请补充"},
    {"seq": 3, "role": "tool", "source": "tool", "text": "template_get 返回 市政监-11"},
]


class CheckpointTests(unittest.TestCase):
    def test_validate_accepts_all_sections(self):
        ok, reason = validate_checkpoint(valid_summary())
        self.assertTrue(ok, reason)

    def test_validate_rejects_missing_section(self):
        ok, reason = validate_checkpoint("## 会话目标\n- x")
        self.assertFalse(ok)
        self.assertIn("missing sections", reason)

    def test_fallback_has_every_section_and_marks_source(self):
        text = fallback_checkpoint(SURFACE)
        self.assertIn("checkpoint_source=fallback", text)
        for section in CHECKPOINT_SECTIONS:
            self.assertIn(f"## {section}", text)
        ok, reason = validate_checkpoint(text)
        self.assertTrue(ok, reason)

    def test_model_summary_used_when_valid(self):
        async def call(messages, max_tokens):
            self.assertEqual(max_tokens, 8192)
            return valid_summary(), {"prompt_tokens": 10, "completion_tokens": 5}

        result = __import__("asyncio").run(summarize_checkpoint(SURFACE, call=call))
        self.assertEqual(result.source, "model")
        self.assertTrue(result.text.startswith("## 会话目标"))
        self.assertEqual(result.usage["completion_tokens"], 5)

    def test_invalid_model_summary_falls_back(self):
        async def call(messages, max_tokens):
            return "太短", None

        result = __import__("asyncio").run(summarize_checkpoint(SURFACE, call=call))
        self.assertEqual(result.source, "fallback")
        self.assertIn("checkpoint_source=fallback", result.text)
        self.assertIn("missing sections", result.error)

    def test_model_exception_falls_back(self):
        async def call(messages, max_tokens):
            raise RuntimeError("gateway down")

        result = __import__("asyncio").run(summarize_checkpoint(SURFACE, call=call))
        self.assertEqual(result.source, "fallback")
        self.assertIn("gateway down", result.error)

    def test_messages_include_prior_checkpoint_and_transcript(self):
        messages = build_messages(SURFACE, prior_summary="## 旧目标\n- 继续")
        joined = "\n".join(str(item["content"]) for item in messages)
        self.assertIn("旧目标", joined)
        self.assertIn("2026-11-27", joined)
        self.assertIn("template_get", joined)


if __name__ == "__main__":
    unittest.main()
