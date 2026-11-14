import unittest

from app.agent.nodes.scope_gate import _clarify_ambiguous_amount


class ScopeGateAmbiguousAmountTest(unittest.TestCase):
    def test_generic_contract_amount_requires_currency_clarification(self):
        reply = _clarify_ambiguous_amount("上个月的合同金额是多少？")
        self.assertIsNotNone(reply)
        self.assertIn("2026 年 11 月", reply)
        self.assertIn("CNY", reply)
        self.assertIn("USD", reply)

    def test_scoped_or_dimensioned_amount_queries_are_not_intercepted(self):
        queries = [
            "10 月出口合同金额是多少？",
            "2026 年各业务员的合同金额是多少？人民币和美元分开看。",
            "2026 年上半年各币种的合同回款金额分别是多少？",
            "2026 年上半年公司的销售成本、毛利和毛利率分别是多少？",
        ]
        for query in queries:
            with self.subTest(query=query):
                self.assertIsNone(_clarify_ambiguous_amount(query))


if __name__ == "__main__":
    unittest.main()
