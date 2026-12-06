import asyncio
import unittest

from app.agent.nodes.recall_column import recall_column
from app.agent.nodes.recall_metric import recall_metric
from app.agent.nodes.recall_value import recall_value
from app.scripts.eval_recall_ablation import (
    evaluate_question,
    expected_metrics,
    expected_tables,
    load_eval_questions,
)


class _Runtime:
    def __init__(self):
        self.context = {}

    def stream_writer(self, message):
        pass


class RecallFlagTest(unittest.TestCase):

    def test_vector_disabled_returns_empty_without_io(self):
        runtime = _Runtime()
        state = {"query": "今年合同额是多少？", "keywords": ["合同"], "enable_vector_recall": False}
        col = asyncio.run(recall_column(state, runtime))
        met = asyncio.run(recall_metric(state, runtime))
        self.assertEqual(col["retrieved_column_infos"], [])
        self.assertEqual(col["recall_scores"], {})
        self.assertEqual(met["retrieved_metric_infos"], [])

    def test_value_disabled_returns_empty_without_io(self):
        runtime = _Runtime()
        state = {"query": "今年各车间的产量？", "keywords": ["车间"], "enable_value_recall": False}
        out = asyncio.run(recall_value(state, runtime))
        self.assertEqual(out["retrieved_value_infos"], [])


class AblationMetricTest(unittest.TestCase):

    def test_expected_tables_excludes_cte(self):
        sql = """
        WITH t AS (SELECT * FROM fact_order)
        SELECT * FROM t JOIN dim_customer ON t.customer_id = dim_customer.customer_id
        """
        self.assertEqual(expected_tables(sql), {"fact_order", "dim_customer"})

    def test_expected_metrics_longest_match(self):
        self.assertEqual(expected_metrics("2026 年上半年各产品类型的毛利率是多少？"), {"毛利率"})
        self.assertEqual(expected_metrics("2026 年各业务员的合同金额和合同数"), {"合同金额", "合同数"})

    def test_eval_subset_has_golden_sql(self):
        items = load_eval_questions()
        self.assertEqual(len(items), 57)
        ids = {item["id"] for item in items}
        self.assertIn("K07" if "K07" in ids else "S01", ids)
        for item in items:
            self.assertTrue(item["golden_sql"])
            self.assertTrue(expected_tables(item["golden_sql"]))

    def test_evaluate_question_hit_and_miss(self):
        question = {
            "id": "S01",
            "question": "2026 年下单的合同中，已发货部分的交付及时率是多少？",
            "golden_sql": "SELECT 1 FROM fact_order",
        }
        merged_hit = {
            "table_infos": [{"name": "fact_order"}],
            "metric_infos": [{"name": "合同交付及时率"}],
        }
        merged_miss = {"table_infos": [{"name": "fact_production"}], "metric_infos": []}
        record = evaluate_question(
            question, {"all": merged_hit, "no_es": merged_hit, "no_vec": merged_miss}
        )
        self.assertTrue(record["groups"]["all"]["table_hit"])
        self.assertTrue(record["groups"]["all"]["metric_hit"])
        self.assertFalse(record["groups"]["no_vec"]["table_hit"])
        self.assertEqual(record["groups"]["no_vec"]["table_missing"], ["fact_order"])
        self.assertEqual(record["groups"]["no_vec"]["metric_missing"], ["合同交付及时率"])


if __name__ == "__main__":
    unittest.main()
