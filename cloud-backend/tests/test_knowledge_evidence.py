"""证据账本测试。"""
from __future__ import annotations

import unittest

from app.services.knowledge_compiler.evidence import EvidenceLedger, verify_citation


class EvidenceTest(unittest.TestCase):
    def test_add_and_dedupe(self):
        ledger = EvidenceLedger()
        result = {"citations": [
            {"kind": "knowledge", "source_name": "a.md", "source_id": "a.md", "chunk_id": 1},
            {"kind": "knowledge", "source_name": "a.md", "source_id": "a.md", "chunk_id": 1},
            {"kind": "knowledge", "source_name": "b.xlsx", "source_id": "b.xlsx", "chunk_id": 2},
        ]}
        ledger.add_result("template_get", result)
        ledger.add_result("template_get", result)
        self.assertEqual(len(ledger.items), 2)
        self.assertEqual([item["evidence_id"] for item in ledger.items], ["ev_1", "ev_2"])

    def test_verified(self):
        ledger = EvidenceLedger()
        ledger.add_result("template_get", {"citations": [
            {"kind": "knowledge", "source_name": "每日资料生成规则.md", "source_id": "x"},
        ]})
        status = verify_citation("依据每日资料生成规则.md，使用市政监-9。", ledger)
        self.assertEqual(status["status"], "verified")

    def test_unverified(self):
        ledger = EvidenceLedger()
        ledger.add_result("template_get", {"citations": [
            {"kind": "knowledge", "source_name": "a.md", "source_id": "x"},
        ]})
        status = verify_citation("市政监-9。", ledger)
        self.assertEqual(status["status"], "unverified")

    def test_unknown_source(self):
        ledger = EvidenceLedger()
        ledger.add_result("template_get", {"citations": [
            {"kind": "knowledge", "source_name": "a.md", "source_id": "x"},
        ]})
        status = verify_citation("依据 b.md 和 a.md。", ledger)
        self.assertEqual(status["status"], "unknown_source")
        self.assertEqual(status["unknown"], ["b.md"])


if __name__ == "__main__":
    unittest.main()
