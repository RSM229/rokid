"""旧 /agent/chat 关键词路由开关。"""
import unittest

from app.config import settings
from app.routers import agent


class LegacyKeywordRoutingFlagTest(unittest.TestCase):
    def test_flag_can_disable_keyword_routing(self):
        original = settings.agent_legacy_keyword_routing
        try:
            settings.agent_legacy_keyword_routing = False
            self.assertFalse(agent._legacy_keyword_routing_enabled())
            settings.agent_legacy_keyword_routing = True
            self.assertTrue(agent._legacy_keyword_routing_enabled())
        finally:
            settings.agent_legacy_keyword_routing = original
