"""claim 级证据抽取与绑定测试。"""
from __future__ import annotations

import unittest

from app.services.knowledge_compiler.evidence import (
    EvidenceLedger, claim_gate, extract_claims, verify_claims,
)


def _ledger(*contents: str) -> EvidenceLedger:
    ledger = EvidenceLedger()
    for index, content in enumerate(contents, 1):
        ledger.add_result("template_get", {
            "reply": content,
            "data": {},
            "citations": [{"kind": "knowledge", "source_name": f"doc{index}.md",
                           "source_id": f"doc{index}.md"}],
        })
    return ledger


class ClaimTest(unittest.TestCase):
    def test_extract_all_types(self):
        claims = extract_claims("2026年12月4日 09:30 旁站 8 人，市政监-9，rule.template_select.08")
        types = {claim["type"] for claim in claims}
        self.assertEqual(types, {"date", "time", "quantity", "form_no", "rule_id"})
        values = {claim["value"] for claim in claims}
        self.assertIn("2026-12-04", values)
        self.assertIn("09:30", values)
        self.assertIn("8人", values)
        self.assertIn("市政监-9", values)
        self.assertIn("rule.template_select.08", values)

    def test_supported(self):
        ledger = _ledger("依据 2026-12-04 市政监-9，8 人，rule.template_select.08")
        result = verify_claims("使用 2026-12-04 的市政监-9，8 人。", ledger)
        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["metrics"]["supported"], 3)
        self.assertEqual(result["metrics"]["unsupported"], 0)

    def test_unsupported_date_blocks(self):
        ledger = _ledger("依据 2026-12-03 市政监-9")
        result = verify_claims("使用 2026-12-04 的市政监-9。", ledger)
        self.assertEqual(result["status"], "unsupported_claim")
        self.assertEqual(result["unsupported_critical"], 1)
        self.assertEqual(result["metrics"]["citation_precision"], 0.5)

    def test_ambiguous(self):
        ledger = _ledger("2026-12-04 项目A", "2026-12-04 项目B")
        result = verify_claims("2026-12-04 旁站。", ledger)
        self.assertEqual(result["claims"][0]["status"], "ambiguous")
        self.assertEqual(result["metrics"]["ambiguous"], 1)

    def test_same_result_multiple_citations_not_ambiguous(self):
        ledger = EvidenceLedger()
        ledger.add_result("template_get", {
            "reply": "2026-12-04 市政监-9",
            "data": {},
            "citations": [
                {"kind": "knowledge", "source_name": "a.md", "source_id": "a.md"},
                {"kind": "knowledge", "source_name": "b.md", "source_id": "b.md"},
            ],
        })
        result = verify_claims("2026-12-04 市政监-9", ledger)
        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["metrics"]["supported"], 2)

    def test_citationless_tool_result_is_evidence(self):
        ledger = EvidenceLedger()
        ledger.add_result("rule_eval", {"reply": "市政监-9", "data": {}, "citations": []})
        result = verify_claims("市政监-9", ledger)
        self.assertEqual(result["status"], "verified")
        self.assertEqual(ledger.items[0]["kind"], "tool_result")

    def test_final_and_ask_user_not_evidence(self):
        ledger = EvidenceLedger()
        ledger.add_result("final", {"reply": "市政监-9", "data": {}, "citations": []})
        ledger.add_result("ask_user", {"reply": "市政监-9", "data": {}, "citations": []})
        self.assertEqual(verify_claims("市政监-9", ledger)["status"], "no_retrieval")

    def test_long_tool_result_token_after_4000(self):
        ledger = EvidenceLedger()
        ledger.add_result("text_search", {
            "reply": "x" * 5000 + " 市政监-9",
            "data": {},
            "citations": [{"kind": "knowledge", "source_name": "a.md", "source_id": "a.md"}],
        })
        self.assertEqual(verify_claims("市政监-9", ledger)["status"], "verified")

    def test_user_provided_is_supported(self):
        ledger = _ledger("市政监-9")
        result = verify_claims("2026-12-04 使用市政监-9", ledger, user_text="2026-12-04 的旁站")
        statuses = {claim["value"]: claim["status"] for claim in result["claims"]}
        self.assertEqual(statuses["2026-12-04"], "user_provided")
        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["metrics"]["user_provided"], 1)

    def test_user_text_not_grounding_unknown(self):
        ledger = _ledger("市政监-9")
        result = verify_claims("2026-12-04 使用市政监-9", ledger)
        self.assertEqual(result["status"], "unsupported_claim")

    def test_zero_supported_not_verified(self):
        ledger = _ledger("2026-12-04")
        result = verify_claims("市政监-9", ledger)
        self.assertEqual(result["status"], "unsupported_claim")

    def test_no_claims(self):
        ledger = _ledger("施工正常")
        self.assertEqual(verify_claims("施工正常。", ledger)["status"], "no_claims")

    def test_no_retrieval(self):
        self.assertEqual(verify_claims("2026-12-04", EvidenceLedger())["status"], "no_retrieval")

    def test_evidence_metadata(self):
        ledger = _ledger("2026-12-04")
        item = ledger.items[0]
        self.assertEqual(item["content_chars"], len("2026-12-04\n{}"))
        self.assertTrue(item["content_digest"])
        self.assertIn("2026-12-04", ledger._items[0].claim_tokens)


    def test_gate_blocks_unsupported(self):
        status = {"status": "unsupported_claim", "unsupported_critical": 1,
                  "claims": [{"type": "date", "value": "2026-12-04", "status": "unsupported"}]}
        gate = claim_gate("使用 2026-12-04。", status)
        # 🔴 2026-12-09：内部警告只进结构化字段，绝不拼进用户可见 reply
        self.assertTrue(gate["blocked"])
        self.assertIn("证据校验未通过", gate["warning"])
        self.assertEqual(gate["reply"], "使用 2026-12-04。")
        self.assertEqual(len(gate["claims"]), 1)

    def test_gate_supported_unchanged(self):
        status = {"status": "verified", "unsupported_critical": 0, "claims": []}
        gate = claim_gate("使用 2026-12-04。", status)
        self.assertFalse(gate["blocked"])
        self.assertEqual(gate["reply"], "使用 2026-12-04。")

    def test_gate_partial_warns(self):
        gate = claim_gate("使用 2026-12-04。", {"status": "partial", "claims": []})
        self.assertFalse(gate["blocked"])
        self.assertIn("证据提示", gate["warning"])

    def test_no_retrieval_not_blocked(self):
        gate = claim_gate("2026-12-04", {"status": "no_retrieval", "claims": []})
        self.assertFalse(gate["blocked"])


if __name__ == "__main__":
    unittest.main()
