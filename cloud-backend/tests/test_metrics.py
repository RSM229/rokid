import importlib
import unittest

from app.services import metrics


class MetricsTests(unittest.TestCase):
    def test_normalize_path(self):
        self.assertEqual(metrics.normalize_path("/api/agent/123"), "/api/agent/{id}")
        self.assertEqual(metrics.normalize_path("/health"), "/health")
        self.assertEqual(metrics.normalize_path(""), "/")

    def test_custom_registry_survives_reload(self):
        # 回归：默认 registry 在 app.main 多次导入时会重复注册 gdjl_* 并抛
        # ValueError；独立 CollectorRegistry 必须允许 reload。
        importlib.reload(metrics)
        body = metrics.render().decode("utf-8")
        self.assertIn("gdjl_http_requests_total", body)
        self.assertIn("gdjl_scheduler_leader", body)

    def test_observe_http(self):
        metrics.observe_http("GET", "/api/x/7", 200, 0.01)
        body = metrics.render().decode("utf-8")
        self.assertIn('path="/api/x/{id}"', body)


if __name__ == "__main__":
    unittest.main()
