import unittest

from app.services.agent_context_budget import (
    ContextBudget,
    estimate_messages_tokens,
    estimate_message_tokens,
    prune_tool_results,
    select_compaction_range,
    select_retained_start,
)


def budget(**overrides):
    values = dict(
        context_window=128_000,
        output_reserve=8_192,
        headroom_tokens=65_536,
        threshold_ratio=0.8,
        retain_ratio=0.16,
        max_tool_result_tokens=2_000,
        summary_max_tokens=8_192,
        chars_per_token=2.0,
    )
    values.update(overrides)
    return ContextBudget(**values)


class ContextBudgetTests(unittest.TestCase):
    def test_threshold_and_retention_use_window_formula(self):
        item = budget()
        item.validate()
        # message_budget=119808; pressure=54272; threshold=min(102400,54272)
        self.assertEqual(item.threshold_tokens, 54_272)
        self.assertEqual(item.retain_tokens, 19_169)

    def test_small_window_with_large_headroom_is_rejected(self):
        item = budget(context_window=32_000)
        with self.assertRaises(ValueError):
            item.validate()

    def test_unknown_window_is_allowed_but_has_no_ratio(self):
        item = budget(context_window=None)
        item.validate()
        self.assertIsNone(item.threshold_tokens)
        self.assertIsNone(item.retain_tokens)
        self.assertIsNone(item.message_budget)

    def test_retention_must_be_below_threshold(self):
        item = budget(retain_ratio=0.9)
        with self.assertRaises(ValueError):
            item.validate()


class TokenEstimateTests(unittest.TestCase):
    def test_message_estimate_includes_content_and_tool_calls(self):
        plain = estimate_message_tokens({"role": "user", "content": "x" * 100})
        with_calls = estimate_message_tokens({
            "role": "assistant",
            "content": "",
            "tool_calls": [{"id": "1", "function": {"name": "x", "arguments": "{}"}}],
        })
        self.assertGreater(plain, 0)
        self.assertGreater(with_calls, 4)
        self.assertGreater(
            estimate_messages_tokens([{"role": "user", "content": "x" * 100}]),
            plain - 1,
        )


class ToolPruneTests(unittest.TestCase):
    def test_prunes_large_tool_results_without_removing_messages(self):
        messages = [
            {"role": "assistant", "content": "", "tool_calls": [
                {"id": f"c{i}", "function": {"name": "read", "arguments": "{}"}}
                for i in range(32)
            ]},
        ]
        messages.extend(
            {"role": "tool", "tool_call_id": f"c{i}", "content": "x" * 8_000}
            for i in range(32)
        )
        spills = []
        pruned, stats = prune_tool_results(
            messages, max_tool_result_tokens=2_000, chars_per_token=2.0,
            spill=lambda text: spills.append(len(text)) or "a" * 32,
        )
        self.assertEqual(len(pruned), len(messages))
        self.assertEqual(stats.pruned, 32)
        self.assertEqual(len(spills), 32)
        self.assertTrue(all(
            message.get("role") != "tool" or len(str(message.get("content"))) < 8_000
            for message in pruned
        ))
        self.assertTrue(all(
            message.get("tool_call_id") for message in pruned if message.get("role") == "tool"
        ))
        self.assertLess(stats.chars_after, stats.chars_before)

    def test_does_not_prune_small_tool_results(self):
        messages = [{"role": "tool", "tool_call_id": "c1", "content": "ok"}]
        pruned, stats = prune_tool_results(messages, max_tool_result_tokens=2_000)
        self.assertEqual(stats.pruned, 0)
        self.assertEqual(pruned[0]["content"], "ok")

    def test_force_prune_can_shrink_again(self):
        messages = [{"role": "tool", "tool_call_id": "c1", "content": "x" * 8_000}]
        once, first = prune_tool_results(messages, max_tool_result_tokens=2_000)
        twice, second = prune_tool_results(
            once, max_tool_result_tokens=500, force=True,
        )
        self.assertEqual(first.pruned, 1)
        self.assertEqual(second.pruned, 1)
        self.assertLess(len(str(twice[0]["content"])), len(str(once[0]["content"])))

    def test_repeated_prune_is_idempotent(self):
        messages = [{"role": "tool", "tool_call_id": "c1", "content": "x" * 8_000}]
        once, first = prune_tool_results(messages, max_tool_result_tokens=2_000)
        self.assertEqual(first.pruned, 1)
        twice, second = prune_tool_results(once, max_tool_result_tokens=2_000)
        self.assertEqual(second.pruned, 0)
        self.assertEqual(twice[0]["content"], once[0]["content"])


class TailSelectionTests(unittest.TestCase):
    def test_tail_never_starts_at_tool_result(self):
        messages = [{"role": "system", "content": "sys"}]
        for index in range(4):
            messages.append({
                "role": "assistant", "content": "", "tool_calls": [
                    {"id": f"c{index}", "function": {"name": "read", "arguments": "{}"}},
                ],
            })
            messages.append({"role": "tool", "tool_call_id": f"c{index}", "content": "x" * 1_000})
            messages.append({"role": "user", "content": f"继续 {index}"})
        start = select_retained_start(messages, retain_tokens=500, chars_per_token=2.0)
        self.assertNotEqual(messages[start].get("role"), "tool")
        if messages[start].get("role") == "assistant":
            self.assertTrue(messages[start].get("tool_calls"))

    def test_compaction_range_keeps_system_head(self):
        messages = [{"role": "system", "content": "sys"}]
        messages.extend(
            {"role": "user", "content": "长内容" * 500} for _ in range(10)
        )
        selected = select_compaction_range(messages, retain_tokens=200, chars_per_token=2.0)
        self.assertIsNotNone(selected)
        start, end = selected
        self.assertEqual(start, 1)
        self.assertGreater(end, start)
        self.assertLess(end, len(messages))


if __name__ == "__main__":
    unittest.main()
