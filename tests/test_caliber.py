import unittest

from app.services.caliber_service import (
    build_caliber,
    derive_currency,
    derive_time_range,
    split_metric_definition,
)

WATERMARK = {
    "text": "数据水位：合同下单数据截至 2026-10-08；基础数据 2025-01-01 ~ 2026-10-09；"
    "扩展数据 2026-01-02 ~ 2026-06-30；库存快照 2026-06-30；应收快照 2026-06-30。",
    "facts": {
        "base_start": "2025-01-01",
        "base_end": "2026-10-09",
        "contract_cutoff": "2026-10-08",
        "extended_start": "2026-01-02",
        "extended_end": "2026-06-30",
        "inventory_snapshot": "2026-06-30",
        "receivable_snapshot": "2026-06-30",
    },
}


class SplitDefinitionTest(unittest.TestCase):
    def test_split_definition_formula_and_notes(self):
        description = (
            "报价转化率，中标单数占已结案报价单数的比例。 计算公式: 中标单数 / (中标单数 + 落标单数) "
            "⚠️ 分母只算已结案。"
        )
        definition, formula = split_metric_definition(description)
        self.assertEqual(definition, "报价转化率，中标单数占已结案报价单数的比例。")
        self.assertEqual(formula, "中标单数 / (中标单数 + 落标单数)")

    def test_description_without_formula_or_empty(self):
        self.assertEqual(split_metric_definition("只有一句话"), ("只有一句话", ""))
        self.assertEqual(split_metric_definition(None), ("", ""))
        self.assertEqual(split_metric_definition(""), ("", ""))

    def test_long_formula_is_truncated(self):
        description = "定义。 计算公式: " + "X" * 300
        _, formula = split_metric_definition(description)
        self.assertEqual(len(formula), 160)
        self.assertTrue(formula.endswith("…"))

    def test_markdown_bold_is_removed(self):
        definition, _ = split_metric_definition("**报价**金额合计。 计算公式: SUM(x)")
        self.assertEqual(definition, "报价金额合计。")


class TimeRangeTest(unittest.TestCase):
    def test_date_literal_single(self):
        sql = "SELECT SUM(amount) FROM fact_order_item WHERE order_date_id = 20260315"
        self.assertEqual(derive_time_range(sql), "2026-03-15")

    def test_date_literal_range(self):
        sql = (
            "SELECT SUM(amount) FROM fact_order_item "
            "WHERE order_date_id BETWEEN 20260101 AND 20260630"
        )
        self.assertEqual(derive_time_range(sql), "2026-01-01 ~ 2026-06-30")

    def test_snapshot_date(self):
        sql = "SELECT SUM(outstanding_amount) FROM fact_receivable WHERE snapshot_date_id = 20260630"
        self.assertEqual(derive_time_range(sql), "快照日 2026-06-30")

    def test_snapshot_without_literal_uses_watermark(self):
        sql = (
            "SELECT SUM(outstanding_amount) FROM fact_receivable "
            "WHERE snapshot_date_id = (SELECT MAX(snapshot_date_id) FROM fact_receivable)"
        )
        self.assertEqual(
            derive_time_range(sql, WATERMARK), "最新快照日 2026-06-30"
        )

    def test_iso_date_range(self):
        sql = "SELECT 1 FROM t WHERE d >= '2026-01-01' AND d <= '2026-06-30'"
        self.assertEqual(derive_time_range(sql), "2026-01-01 ~ 2026-06-30")

    def test_year_and_quarter_and_month(self):
        self.assertEqual(derive_time_range("... WHERE year = 2026"), "2026 年")
        self.assertEqual(derive_time_range("... WHERE year = 2026 AND quarter = 'Q1'"), "2026 年 Q1")
        self.assertEqual(derive_time_range("... WHERE year = 2026 AND month = 3"), "2026 年 3 月")
        self.assertEqual(
            derive_time_range("... WHERE year = 2026 AND month BETWEEN 1 AND 6"),
            "2026 年 1–6 月",
        )
        self.assertEqual(
            derive_time_range("... WHERE year IN (2025, 2026) AND quarter IN ('Q1','Q2')"),
            "2025、2026 年 Q1、Q2",
        )
        self.assertEqual(derive_time_range("... WHERE year BETWEEN 2025 AND 2026"), "2025–2026 年")

    def test_unbounded_returns_explicit_note(self):
        self.assertEqual(derive_time_range("SELECT COUNT(*) FROM fact_order"), "未限定时间范围")
        self.assertEqual(derive_time_range(None), "未限定时间范围")

    def test_column_names_not_mistaken_for_predicates(self):
        sql = "SELECT order_month, year FROM t"
        self.assertEqual(derive_time_range(sql), "未限定时间范围")


class CurrencyTest(unittest.TestCase):
    def test_currency_from_result_rows(self):
        rows = [{"currency": "CNY", "amt": 1}, {"currency": "USD", "amt": 2}]
        self.assertEqual(
            derive_currency([], "SELECT 1", rows), "CNY、USD（分币种）"
        )
        self.assertEqual(
            derive_currency([], "SELECT 1", [{"currency": "CNY", "amt": 1}]), "CNY"
        )
        self.assertEqual(
            derive_currency([], "SELECT 1", [{"币种": "USD", "amt": 1}]), "USD"
        )

    def test_currency_from_sql(self):
        sql = "SELECT SUM(amount) FROM fact_receipt WHERE currency = 'USD'"
        self.assertEqual(derive_currency([], sql, None), "USD")
        sql_in = "SELECT SUM(amount) FROM fact_receipt WHERE currency IN ('CNY', 'USD')"
        self.assertEqual(derive_currency([], sql_in, None), "CNY、USD（分币种）")

    def test_currency_from_metric_description(self):
        metas = [{"description": "金额按 currency 分币种（USD / CNY）。"}]
        self.assertEqual(derive_currency(metas, "SELECT 1", None), "按 CNY / USD 分币种")
        metas = [{"description": "汇率固定 7.2（1 USD = 7.2 CNY），折算为 CNY。"}]
        self.assertEqual(
            derive_currency(metas, "SELECT 1", None), "人民币（CNY，USD 按 7.2 折算）"
        )
        metas = [{"description": "收入（CNY），可直接汇总。"}]
        self.assertEqual(derive_currency(metas, "SELECT 1", None), "人民币（CNY）")
        metas = [{"description": "中标单数占已结案报价单数的比例。"}]
        self.assertEqual(derive_currency(metas, "SELECT 1", None), "不涉及（非金额指标）")


class BuildCaliberTest(unittest.TestCase):
    def test_no_metric_hit_returns_none(self):
        self.assertIsNone(build_caliber([], "SELECT 1", [], WATERMARK))
        self.assertIsNone(build_caliber(None, "SELECT 1", [], WATERMARK))
        # 语义层里没有的指标名跳过，不编造
        self.assertIsNone(build_caliber(["不存在的指标"], "SELECT 1", [], WATERMARK))

    def test_metric_caliber_from_semantic_layer(self):
        sql = (
            "SELECT currency, SUM(quote_amount) FROM fact_quotation "
            "WHERE quote_date_id BETWEEN 20260101 AND 20260630 GROUP BY currency"
        )
        rows = [{"currency": "CNY", "amount": 10}, {"currency": "USD", "amount": 5}]
        caliber = build_caliber(["报价金额"], sql, rows, WATERMARK)
        self.assertIsNotNone(caliber)
        self.assertEqual(caliber["metrics"][0]["name"], "报价金额")
        self.assertIn("报价单", caliber["metrics"][0]["definition"])
        self.assertEqual(caliber["metrics"][0]["formula"], "SUM(fact_quotation.quote_amount)")
        self.assertNotIn("⚠️", caliber["metrics"][0]["definition"])
        self.assertEqual(caliber["currency"], "CNY、USD（分币种）")
        self.assertEqual(caliber["time_range"], "2026-01-01 ~ 2026-06-30")
        self.assertEqual(caliber["watermark"], WATERMARK["text"])
        self.assertIn("指标：报价金额——", caliber["text"])
        self.assertIn("公式：SUM(fact_quotation.quote_amount)", caliber["text"])
        self.assertIn("币种：CNY、USD（分币种）", caliber["text"])
        self.assertIn("时间范围：2026-01-01 ~ 2026-06-30", caliber["text"])

    def test_unknown_metric_skipped_but_known_kept(self):
        caliber = build_caliber(["中标率", "不存在的指标"], "SELECT 1", [], WATERMARK)
        self.assertEqual([m["name"] for m in caliber["metrics"]], ["中标率"])
        self.assertEqual(caliber["currency"], "不涉及（非金额指标）")
        self.assertEqual(caliber["time_range"], "未限定时间范围")

    def test_duplicate_metrics_are_deduped(self):
        caliber = build_caliber(["中标率", "中标率"], None, None, WATERMARK)
        self.assertEqual(len(caliber["metrics"]), 1)

    def test_missing_watermark_is_tolerated(self):
        caliber = build_caliber(["中标率"], None, None, None)
        self.assertIsNone(caliber["watermark"])
        self.assertTrue(caliber["text"].startswith("指标：中标率——"))


if __name__ == "__main__":
    unittest.main()
