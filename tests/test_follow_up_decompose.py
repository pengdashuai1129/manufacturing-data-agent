import unittest

from app.agent.follow_up import resolve_follow_up
from app.agent.query_decompose import decompose_query


class FollowUpTest(unittest.TestCase):

    def test_time_omission_inherits_object(self):
        r = resolve_follow_up("那上个月呢？", ["今年合同额是多少？"])
        self.assertIsNotNone(r)
        self.assertEqual(r.resolved_query, "上个月合同额是多少？")
        self.assertIn("今年合同额是多少", r.note)

    def test_time_replacement_year(self):
        r = resolve_follow_up("那2025年呢", ["今年各车间的产量是多少？"])
        self.assertEqual(r.resolved_query, "2025年各车间的产量是多少？")

    def test_object_omission_inherits_time_and_subject(self):
        r = resolve_follow_up("那回款呢？", ["今年各业务员的合同额是多少？"])
        self.assertEqual(r.resolved_query, "今年各业务员的回款是多少？")

    def test_combo_replaces_time_and_object(self):
        r = resolve_follow_up("那上个月的回款呢？", ["今年各业务员的合同额是多少？"])
        self.assertEqual(r.resolved_query, "上个月各业务员的回款是多少？")

    def test_chain_of_follow_ups(self):
        r = resolve_follow_up("那今年呢", ["上个月合同额是多少？", "那上季度呢"])
        self.assertEqual(r.resolved_query, "今年合同额是多少？")

    def test_employee_switch(self):
        employees = [
            {"employee_id": "E001", "employee_name": "张三", "department": "业务部", "alias": "老A"},
            {"employee_id": "E002", "employee_name": "李四", "department": "业务部", "alias": "老B"},
        ]
        r = resolve_follow_up("那老B呢？", ["今年老A的合同额是多少？"], employees=employees)
        self.assertIsNotNone(r)
        self.assertEqual(r.resolved_query, "今年老B的合同额是多少？")

    def test_full_standalone_question_not_rewritten(self):
        r = resolve_follow_up(
            "那今年各车间的产量是多少？", ["今年合同额是多少？"]
        )
        self.assertIsNone(r)

    def test_no_history_or_empty(self):
        self.assertIsNone(resolve_follow_up("那上个月呢？", []))
        self.assertIsNone(resolve_follow_up("", ["今年合同额是多少？"]))
        self.assertIsNone(resolve_follow_up("那上个月呢？", ["   "]))


class DecomposeTest(unittest.TestCase):

    def test_k07_two_sentences_splits_and_inherits_time(self):
        subs = decompose_query("今年不良品总共多少件？哪个车间的不良最多？")
        self.assertEqual(subs, ["今年不良品总共多少件？", "今年哪个车间的不良最多？"])

    def test_k07_comma_and_dunhao_variants(self):
        self.assertEqual(
            decompose_query("今年不良品总共多少件、哪个车间的不良最多？"),
            ["今年不良品总共多少件？", "今年哪个车间的不良最多？"],
        )
        self.assertEqual(
            decompose_query("今年不良品总共多少件，哪个车间的不良最多？"),
            ["今年不良品总共多少件？", "今年哪个车间的不良最多？"],
        )
        self.assertEqual(
            decompose_query("今年不良品总共多少件?哪个车间的不良最多?"),
            ["今年不良品总共多少件？", "今年哪个车间的不良最多？"],
        )

    def test_m09_meta_tail_kept_single(self):
        q = "2026 年公司总产量和车间加工量合计分别是多少？能不能把两者加起来当成公司总产出？"
        self.assertEqual(decompose_query(q), [q])

    def test_pronoun_tail_not_split(self):
        q = "2026 年报价金额最高的业务员是谁？他今年成交了多少？"
        self.assertEqual(decompose_query(q), [q])

    def test_continuation_tail_not_split(self):
        q = "2026 年完工的生产指令里，延期原因主要有哪些、各多少条？"
        self.assertEqual(decompose_query(q), [q])
        q2 = "2026 年各车间的工序不良率是多少？哪个车间最高？"
        subs = decompose_query(q2)
        self.assertEqual(subs, ["2026 年各车间的工序不良率是多少？", "2026 年哪个车间的不良率最高？"])

    def test_simple_questions_unchanged(self):
        for q in (
            "2026 年各业务员的中标率排名是怎样的？",
            "2026 年出口业务里，合同金额最高的 5 个客户是谁？",
            "2026 年上半年各供应商的采购金额（分币种）和到货及时率分别是多少？",
            "2026 年上半年公司的销售成本、毛利和毛利率分别是多少？",
            "2026 年 1 到 6 月各月的公司产量分别是多少？",
        ):
            self.assertEqual(decompose_query(q), [q])

    def test_three_sub_questions(self):
        subs = decompose_query("今年合同额是多少？回款是多少？哪个月回款最多？")
        self.assertEqual(len(subs), 3)
        self.assertEqual(subs[0], "今年合同额是多少？")
        self.assertTrue(subs[1].startswith("今年"))
        self.assertTrue(subs[2].startswith("今年"))


if __name__ == "__main__":
    unittest.main()
