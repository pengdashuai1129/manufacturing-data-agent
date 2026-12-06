import unittest

from app.agent.nodes.scope_gate import build_scope_gate_prompt
from app.services.csv_precheck_service import build_csv_precheck
from app.services.watermark_service import (
    build_watermark,
    get_watermark,
    invalidate_watermark_cache,
)

FACTS = {
    "order_date": {"min": 20250101, "max": 20261008},
    "quote_date": {"min": 20250101, "max": 20261009},
    "sample_date": {"min": 20250101, "max": 20260918},
    "plan_done_date": {"min": 20250122, "max": 20261122},
    "actual_done_date": {"min": 20250119, "max": 20261006},
    "process_done_date": {"min": 20250110, "max": 20261009},
    "purchase_order_date": {"min": 20260118, "max": 20260620},
    "purchase_arrival_date": {"min": 20260205, "max": 20260623},
    "material_required_date": {"min": 20260102, "max": 20260614},
    "inventory_flow_date": {"min": 20260102, "max": 20260623},
    "inventory_snapshot_date": {"min": 20260131, "max": 20260630},
    "receipt_date": {"min": 20260104, "max": 20260630},
    "receivable_snapshot_date": {"min": 20260630, "max": 20260630},
}


class WatermarkTest(unittest.TestCase):
    def test_build_watermark_from_facts(self):
        wm = build_watermark(FACTS)
        f = wm["facts"]
        self.assertEqual(f["base_start"], "2025-01-01")
        self.assertEqual(f["base_end"], "2026-10-09")
        self.assertEqual(f["contract_cutoff"], "2026-10-08")
        self.assertEqual(f["extended_start"], "2026-01-02")
        self.assertEqual(f["extended_end"], "2026-06-30")
        self.assertEqual(f["inventory_snapshot"], "2026-06-30")
        self.assertEqual(f["receivable_snapshot"], "2026-06-30")
        self.assertIn("合同下单数据截至 2026-10-08", wm["text"])
        self.assertIn("2025-01-01 ~ 2026-10-09", wm["text"])
        self.assertIn("2026-01-02 ~ 2026-06-30", wm["text"])
        self.assertIn("库存快照 2026-06-30", wm["text"])
        self.assertIn("应收快照 2026-06-30", wm["text"])

    def test_watermark_follows_data_not_hardcoded(self):
        changed = {k: dict(v) for k, v in FACTS.items()}
        changed["order_date"] = {"min": 20250101, "max": 20261105}
        changed["receivable_snapshot_date"] = {"min": 20260930, "max": 20260930}
        wm = build_watermark(changed)
        self.assertEqual(wm["facts"]["contract_cutoff"], "2026-11-05")
        self.assertIn("合同下单数据截至 2026-11-05", wm["text"])
        self.assertIn("应收快照 2026-09-30", wm["text"])

    def test_missing_facts_do_not_crash(self):
        wm = build_watermark({})
        self.assertEqual(wm["facts"]["base_start"], None)
        self.assertTrue(wm["text"].startswith("数据水位："))

    def test_get_watermark_caches_and_invalidates(self):
        class FakeRepo:
            def __init__(self):
                self.calls = 0

            async def get_date_coverage(self):
                self.calls += 1
                return FACTS

        import asyncio

        invalidate_watermark_cache()
        repo = FakeRepo()
        first = asyncio.run(get_watermark(repo))
        second = asyncio.run(get_watermark(repo))
        self.assertEqual(first["text"], second["text"])
        self.assertEqual(repo.calls, 1)
        invalidate_watermark_cache()
        asyncio.run(get_watermark(repo))
        self.assertEqual(repo.calls, 2)

    def test_scope_gate_prompt_uses_watermark(self):
        wm = build_watermark(FACTS)
        prompt = build_scope_gate_prompt("测试问题", watermark=wm)
        self.assertIn("2025-01-01 ~ 2026-10-09", prompt)
        self.assertIn("2026-01-02 ~ 2026-06-30", prompt)
        self.assertIn("应收最新快照为 2026-06-30", prompt)
        self.assertIn("库存最新快照为 2026-06-30", prompt)


CLEAN_CSV = (
    "order_id,customer_id,employee_id,order_date,ship_date,actual_ship_date,currency,order_status,"
    "delay_reason,product_id,quantity,unit_price,plan_done_date,actual_done_date,production_delay_reason\n"
    "DEMO-0001,C001,E001,2026-03-01,2026-04-15,,USD,,,P001,100,12.5,2026-03-26,,\n"
    "DEMO-0001,C001,E001,2026-03-01,2026-04-15,,USD,,,P002,50,8.8,2026-03-26,,\n"
)


class CsvPrecheckTest(unittest.TestCase):
    def test_clean_csv(self):
        p = build_csv_precheck(CLEAN_CSV)
        self.assertEqual(p["total_rows"], 2)
        self.assertEqual(p["order_count"], 1)
        self.assertEqual(p["conflict_count"], 0)
        self.assertFalse(p["has_conflict"])
        self.assertIn("actual_ship_date", p["empty_columns"])
        self.assertIn("delay_reason", p["empty_columns"])
        self.assertIn("未发现口径冲突", p["summary"])

    def test_bom_is_stripped(self):
        p = build_csv_precheck("﻿" + CLEAN_CSV)
        self.assertEqual(p["total_rows"], 2)
        self.assertNotIn("﻿order_id", p["empty_columns"])

    def test_currency_mixed_and_unknown(self):
        text = CLEAN_CSV.replace(
            "DEMO-0001,C001,E001,2026-03-01,2026-04-15,,USD,,,P002,50,8.8,2026-03-26,,\n",
            "DEMO-0001,C001,E001,2026-03-01,2026-04-15,,CNY,,,P002,50,8.8,2026-03-26,,\n",
        )
        p = build_csv_precheck(text)
        types = [c["type"] for c in p["conflicts"]]
        self.assertIn("currency_mixed", types)
        mixed = next(c for c in p["conflicts"] if c["type"] == "currency_mixed")
        self.assertEqual(mixed["order_id"], "DEMO-0001")
        self.assertEqual(mixed["value"], "USD / CNY")
        self.assertEqual(p["conflict_counts"]["currency_mixed"], 1)

        bad = CLEAN_CSV.replace("USD", "EURO", 1)
        p2 = build_csv_precheck(bad)
        self.assertEqual(p2["conflict_counts"]["currency_unknown"], 1)

    def test_date_format_and_numeric_anomalies(self):
        text = CLEAN_CSV.replace("2026-03-01", "2026/03/01", 1)
        text = text.replace("P002,50,8.8", "P002,0,-3", 1)
        text = text.replace("2026-04-15", "2026-13-40", 1)
        p = build_csv_precheck(text)
        self.assertEqual(p["conflict_counts"]["date_format"], 2)
        self.assertEqual(p["conflict_counts"]["numeric_invalid"], 2)
        date_conflicts = [c for c in p["conflicts"] if c["type"] == "date_format"]
        self.assertTrue(any(c["value"] == "2026/03/01" for c in date_conflicts))
        self.assertTrue(any(c["value"] == "2026-13-40" for c in date_conflicts))
        self.assertEqual(p["conflict_count"], p["conflict_counts"]["date_format"]
                         + p["conflict_counts"]["numeric_invalid"])

    def test_empty_csv(self):
        p = build_csv_precheck("")
        self.assertEqual(p["total_rows"], 0)
        self.assertEqual(p["conflict_count"], 0)


if __name__ == "__main__":
    unittest.main()
