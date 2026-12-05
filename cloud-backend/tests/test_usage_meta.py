import unittest

import httpx

from app.services.model_gateway import _provider_http_error, _usage_from_body, is_context_window_error


class UsageNormalizationTests(unittest.TestCase):
    def test_reads_provider_usage_and_cache_details(self):
        usage = _usage_from_body({"usage": {
            "prompt_tokens": 100,
            "completion_tokens": 20,
            "total_tokens": 120,
            "prompt_tokens_details": {"cached_tokens": 80},
        }})
        self.assertEqual(usage["prompt_tokens"], 100)
        self.assertEqual(usage["completion_tokens"], 20)
        self.assertEqual(usage["total_tokens"], 120)
        self.assertEqual(usage["cached_tokens"], 80)
        self.assertTrue(usage["cache_reported"])

    def test_missing_cache_details_is_not_reported_as_zero(self):
        usage = _usage_from_body({"usage": {"prompt_tokens": 10, "completion_tokens": 2}})
        self.assertEqual(usage["cached_tokens"], 0)
        self.assertFalse(usage["cache_reported"])

    def test_missing_usage_returns_none(self):
        self.assertIsNone(_usage_from_body({}))
        self.assertIsNone(_usage_from_body({"usage": {}}))

    def test_context_window_error_is_normalized(self):
        message = _provider_http_error(httpx.Response(
            400, json={"error": {"message": "maximum context length exceeded"}},
        ))
        self.assertIn("CONTEXT_WINDOW_EXCEEDED", message)
        self.assertTrue(is_context_window_error(message))
        self.assertFalse(is_context_window_error("普通 400 参数错误"))


if __name__ == "__main__":
    unittest.main()
