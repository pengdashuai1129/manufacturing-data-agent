import unittest
from datetime import date

from app.agent.nodes.scope_gate import build_scope_gate_prompt
from app.agent.semantic_layer import (
    find_modeled_term,
    get_semantic_layer,
    modeled_fields_text,
)


class SemanticLayerCompletenessTest(unittest.TestCase):
    def test_scope_gate_prompt_contains_every_modeled_column_and_metric(self):
        layer = get_semantic_layer()
        prompt = build_scope_gate_prompt("测试问题", today=date(2026, 12, 24))

        for table, columns in layer.columns_by_table.items():
            self.assertIn(table, prompt)
            for column in columns:
                with self.subTest(table=table, column=column):
                    self.assertIn(column, prompt)
        for metric in layer.metrics:
            with self.subTest(metric=metric):
                self.assertIn(metric, prompt)

        # 回归 BL08：defect_type 必须来自 meta_config 自动生成，而不是手写清单
        self.assertIn("defect_type", prompt)
        self.assertIn("fact_production_process", prompt)
        self.assertNotIn("{modeled_fields}", prompt)
        self.assertNotIn("{modeled_metrics}", prompt)
        self.assertNotIn("{modeled_tables}", prompt)

    def test_modeled_fields_text_covers_all_tables(self):
        layer = get_semantic_layer()
        text = modeled_fields_text(layer)
        self.assertEqual(layer.column_count, sum(len(c) for c in layer.columns_by_table.values()))
        self.assertIn("defect_type", text)
        self.assertGreaterEqual(layer.column_count, 186)

    def test_find_modeled_term_matches_aliases(self):
        self.assertEqual(find_modeled_term("2026年出的不良品，按不良类型分哪个最多？"), "不良类型")
        self.assertIsNotNone(find_modeled_term("2026年缺陷类型分布"))
        self.assertIsNone(find_modeled_term("2026年退货率是多少？"))


if __name__ == "__main__":
    unittest.main()
