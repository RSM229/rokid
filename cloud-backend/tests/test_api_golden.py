"""API contract golden（W7 基座）。

只覆盖不依赖 DB 写入的稳定端点：
  - GET /health
  - GET /api/agent/tools（override 登录依赖）
"""
from __future__ import annotations

import json
import os
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
from app.routers.auth import get_current_user

GOLDEN_DIR = Path(__file__).resolve().parent / "golden"
AGENT_TOOLS_GOLDEN = GOLDEN_DIR / "agent_tools.json"


class FakeUser:
    id = 7
    username = "golden"
    real_name = "Golden"

    def has_permission(self, _permission: str) -> bool:
        return True


class ApiGoldenTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app.dependency_overrides[get_current_user] = lambda: FakeUser()
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        app.dependency_overrides.pop(get_current_user, None)

    def test_health_shape(self):
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {"status": "ok", "service": "gdjl-cloud-backend"},
        )

    def test_agent_tools_golden(self):
        response = self.client.get("/api/agent/tools")
        self.assertEqual(response.status_code, 200)
        payload = response.json()

        if os.getenv("UPDATE_GOLDEN") == "1":
            GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
            AGENT_TOOLS_GOLDEN.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            return

        self.assertTrue(
            AGENT_TOOLS_GOLDEN.exists(),
            f"缺少 golden 文件：{AGENT_TOOLS_GOLDEN}；用 UPDATE_GOLDEN=1 生成",
        )
        expected = json.loads(AGENT_TOOLS_GOLDEN.read_text(encoding="utf-8"))
        self.assertEqual(payload, expected)


if __name__ == "__main__":
    unittest.main()
