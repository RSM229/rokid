import os
import unittest
from unittest.mock import patch

from app.services.model_profiles import ModelProfile, output_budget, profile_for


class ProfileTests(unittest.TestCase):
    def test_official_deepseek_profile(self):
        p = profile_for("bailian", "deepseek-v4.1-flash-1017")
        self.assertEqual(p.context_window, 1_000_000)
        self.assertEqual(p.max_output_tokens, 65_536)
        self.assertEqual(p.thinking, "high")
        self.assertEqual(p.max_concurrency, 32)

    def test_local_deepseek_profile(self):
        p = profile_for("", "deepseek-v4.1-flash")
        self.assertEqual(p.context_window, 1_048_576)
        self.assertEqual(p.max_output_tokens, 16_384)
        self.assertEqual(p.thinking, "none")
        self.assertEqual(p.max_concurrency, 16)

    def test_qwen_is_conservative(self):
        p = profile_for("bailian", "qwen3.7-plus")
        self.assertEqual(p.context_window, 131_072)
        self.assertEqual(p.max_output_tokens, 16_384)
        self.assertEqual(p.max_concurrency, 16)

    def test_unknown_model_falls_back(self):
        p = profile_for("x", "unknown")
        self.assertEqual(p.context_window, 131_072)
        self.assertEqual(p.max_concurrency, 4)

    def test_env_override(self):
        raw = '{"bailian|deepseek-v4.1-flash-1017":{"context_window":200000,"max_output_tokens":8192,"thinking":"none","max_concurrency":2}}'
        with patch.dict(os.environ, {"AGENT_MODEL_PROFILES_JSON": raw}, clear=False):
            p = profile_for("bailian", "deepseek-v4.1-flash-1017")
            self.assertEqual(p.context_window, 200_000)
            self.assertEqual(p.max_output_tokens, 8192)
            self.assertFalse(p.thinking_enabled)

    def test_output_budget_respects_window_and_cap(self):
        p = ModelProfile("x", "m", 10_000, 4_000, "none", 1)
        self.assertEqual(output_budget(p, 1_000), 4_000)
        self.assertEqual(output_budget(p, 9_500), 1_024)
        self.assertEqual(output_budget(p, 2_000), 4_000)


if __name__ == "__main__":
    unittest.main()
