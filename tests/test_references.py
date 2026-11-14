import asyncio
import types
import unittest
from datetime import date
from unittest.mock import patch

from app.agent.nodes import scope_gate as scope_gate_module
from app.agent.references import (
    build_vague_action_clarify,
    check_mention_permission,
    is_vague_action_query,
    resolve_employee_mentions,
    resolve_relative_time,
)
from app.entities.user import User
from app.services.row_policy import RowPolicyDenied

EMPLOYEES = [
    {"employee_id": "E001", "employee_name": "陈晓", "department": "业务部", "employee_role": "业务员", "alias": "老A,A姐,晓晓"},
    {"employee_id": "E002", "employee_name": "林悦", "department": "业务部", "employee_role": "业务员", "alias": "小B,B姐,悦悦"},
    {"employee_id": "E003", "employee_name": "苏航", "department": "业务部", "employee_role": "业务员", "alias": "老C,C哥,小航"},
    {"employee_id": "E004", "employee_name": "郑远", "department": "业务部", "employee_role": "业务员", "alias": "D哥,小D,远远"},
    {"employee_id": "E007", "employee_name": "何川", "department": "运营部-销售内勤科", "employee_role": "销售内勤", "alias": "小E,E哥"},
]

TODAY = date(2026, 12, 24)


def make_user(role: str, employee_id: str | None) -> User:
    return User(
        user_id=employee_id or role,
        username=employee_id or role,
        password_hash="",
        display_name=None,
        role=role,
        employee_id=employee_id,
        status="active",
    )


class AliasResolutionTest(unittest.TestCase):
    def test_alias_hits_employee(self):
        mentions = resolve_employee_mentions("老A上个月做了多少", EMPLOYEES)
        self.assertEqual(len(mentions), 1)
        self.assertEqual(mentions[0].employee_id, "E001")
        self.assertEqual(mentions[0].token, "老A")
        self.assertEqual(mentions[0].matched_by, "alias")

    def test_nickname_and_full_name_resolution(self):
        self.assertEqual(resolve_employee_mentions("小B上季度做了多少", EMPLOYEES)[0].employee_id, "E002")
        self.assertEqual(resolve_employee_mentions("D哥今年以来合同额", EMPLOYEES)[0].employee_id, "E004")
        self.assertEqual(resolve_employee_mentions("陈晓的合同数", EMPLOYEES)[0].employee_id, "E001")

    def test_same_employee_not_duplicated(self):
        mentions = resolve_employee_mentions("陈晓（老A）这个月", EMPLOYEES)
        self.assertEqual(len(mentions), 1)

    def test_no_mention(self):
        self.assertEqual(resolve_employee_mentions("今年各业务员的合同金额", EMPLOYEES), [])


class RelativeTimeTest(unittest.TestCase):
    def test_last_month(self):
        rel = resolve_relative_time("老A上个月做了多少", TODAY)
        self.assertIsNotNone(rel)
        self.assertEqual(rel.start, date(2026, 11, 1))
        self.assertEqual(rel.end, date(2026, 11, 30))
        self.assertEqual(rel.label, "2026 年 11 月")

    def test_last_quarter(self):
        rel = resolve_relative_time("老A上季度合同额", TODAY)
        self.assertEqual(rel.start, date(2026, 7, 1))
        self.assertEqual(rel.end, date(2026, 9, 30))
        self.assertIn("Q3", rel.label)

    def test_year_to_date(self):
        rel = resolve_relative_time("今年以来老A签了多少合同", TODAY)
        self.assertEqual(rel.start, date(2026, 1, 1))
        self.assertEqual(rel.end, TODAY)

    def test_last_quarter_cross_year(self):
        rel = resolve_relative_time("上季度", date(2026, 2, 10))
        self.assertEqual(rel.start, date(2025, 10, 1))
        self.assertEqual(rel.end, date(2025, 12, 31))

    def test_no_relative_time(self):
        self.assertIsNone(resolve_relative_time("2026 年各业务员合同金额", TODAY))


class VagueActionTest(unittest.TestCase):
    def test_vague_action_without_metric_is_clarified(self):
        self.assertTrue(is_vague_action_query("老A上个月做了多少"))
        self.assertTrue(is_vague_action_query("小B上季度干了多少"))
        reply = build_vague_action_clarify(
            resolve_employee_mentions("老A上个月做了多少", EMPLOYEES),
            resolve_relative_time("老A上个月做了多少", TODAY),
            TODAY,
        )
        self.assertIn("2026 年 11 月", reply)
        self.assertIn("陈晓", reply)
        self.assertIn("①", reply)
        self.assertIn("②", reply)
        self.assertIn("③", reply)
        self.assertIn("合同", reply)
        self.assertIn("回款", reply)
        self.assertIn("订单数", reply)

    def test_explicit_metric_is_not_clarified(self):
        for query in [
            "老A上季度做了多少合同额",
            "老A上季度做了多少回款",
            "老A上季度签了几份合同",
            "老A上季度做了多少单",
            "老A上季度做了多少合同金额",
        ]:
            with self.subTest(query=query):
                self.assertFalse(is_vague_action_query(query))

    def test_existing_questions_not_intercepted(self):
        for query in [
            "今年各业务员的合同金额排名是怎样的？",
            "今年各业务员的业绩怎么样？",
            "2026 年报价金额最高的业务员是谁？他今年成交了多少？",
            "2026 年上半年各业务员的回款率是多少？",
        ]:
            with self.subTest(query=query):
                self.assertFalse(is_vague_action_query(query))


class PermissionTest(unittest.TestCase):
    def test_salesman_cannot_query_other_via_alias(self):
        mentions = resolve_employee_mentions("老A上季度合同额", EMPLOYEES)
        with self.assertRaises(RowPolicyDenied):
            check_mention_permission(make_user("salesman", "E002"), mentions, EMPLOYEES)

    def test_salesman_can_query_self_via_alias(self):
        mentions = resolve_employee_mentions("小B上季度合同额", EMPLOYEES)
        check_mention_permission(make_user("salesman", "E002"), mentions, EMPLOYEES)

    def test_sales_manager_can_query_subordinate(self):
        mentions = resolve_employee_mentions("小B上季度合同额", EMPLOYEES)
        check_mention_permission(make_user("sales_manager", "E001"), mentions, EMPLOYEES)

    def test_sales_manager_cannot_query_other_department(self):
        mentions = resolve_employee_mentions("小E上季度合同额", EMPLOYEES)
        with self.assertRaises(RowPolicyDenied):
            check_mention_permission(make_user("sales_manager", "E001"), mentions, EMPLOYEES)

    def test_boss_can_query_anyone(self):
        mentions = resolve_employee_mentions("老A上季度合同额", EMPLOYEES)
        check_mention_permission(make_user("boss", None), mentions, EMPLOYEES)


class FakeDWRepository:
    def __init__(self, employees=None):
        self.employees = employees or EMPLOYEES

    async def list_employees(self):
        return self.employees


class FakeLLM:
    def __init__(self, reply: str):
        self.reply = reply
        self.prompts: list[str] = []

    async def ainvoke(self, prompt: str):
        self.prompts.append(prompt)
        return types.SimpleNamespace(content=self.reply)


def make_runtime(user: User, dw_repo=None, llm=None):
    runtime = types.SimpleNamespace(
        stream_writer=lambda *_: None,
        context={"dw_mysql_repository": dw_repo or FakeDWRepository(), "user": user},
    )
    return runtime


class ScopeGateIntegrationTest(unittest.TestCase):
    def test_vague_alias_time_question_is_clarified_without_llm(self):
        fake_llm = FakeLLM('{"action": "query", "reply": ""}')
        runtime = make_runtime(make_user("boss", None), FakeDWRepository(), fake_llm)
        with patch.object(scope_gate_module, "llm", fake_llm):
            result = asyncio.run(scope_gate_module.scope_gate({"query": "老A上个月做了多少"}, runtime))
        self.assertEqual(result["answer_type"], "clarify")
        self.assertIn("2026 年 11 月", result["answer"])
        self.assertIn("陈晓", result["answer"])
        self.assertEqual(fake_llm.prompts, [])

    def test_alias_does_not_bypass_permission(self):
        fake_llm = FakeLLM('{"action": "query", "reply": ""}')
        runtime = make_runtime(make_user("salesman", "E002"), FakeDWRepository(), fake_llm)
        with patch.object(scope_gate_module, "llm", fake_llm):
            with self.assertRaises(RowPolicyDenied):
                asyncio.run(scope_gate_module.scope_gate({"query": "老A上季度合同额是多少"}, runtime))
        self.assertEqual(fake_llm.prompts, [])

    def test_manager_alias_question_gets_query_hints(self):
        fake_llm = FakeLLM('{"action": "query", "reply": ""}')
        runtime = make_runtime(make_user("sales_manager", "E001"), FakeDWRepository(), fake_llm)
        with patch.object(scope_gate_module, "llm", fake_llm):
            result = asyncio.run(
                scope_gate_module.scope_gate({"query": "小B上季度合同额是多少"}, runtime)
            )
        self.assertIsNone(result["answer_type"])
        self.assertIn("E002", result["query_hints"])
        self.assertIn("20260701", result["query_hints"])
        self.assertIn("林悦", result["alias_keywords"])
        # 指代解析结果必须写进 scope_gate 提示词，LLM 才不会反问「小B是谁 / 上季度是哪天」
        self.assertEqual(len(fake_llm.prompts), 1)
        self.assertIn("林悦", fake_llm.prompts[0])
        self.assertIn("2026 年第3季度", fake_llm.prompts[0])
        self.assertIn("不得再反问", fake_llm.prompts[0])

    def test_first_person_question_gets_self_hint(self):
        fake_llm = FakeLLM('{"action": "query", "reply": ""}')
        runtime = make_runtime(make_user("salesman", "E002"), FakeDWRepository(), fake_llm)
        with patch.object(scope_gate_module, "llm", fake_llm):
            result = asyncio.run(
                scope_gate_module.scope_gate(
                    {"query": "我今年上半年名下客户的回款金额一共是多少？"}, runtime
                )
            )
        self.assertIsNone(result["answer_type"])
        self.assertIn("第一人称指代", result["query_hints"])
        self.assertIn("E002", result["query_hints"])
        self.assertIn("林悦", result["query_hints"])

    def test_deterministic_does_not_override_time_coverage_no_data(self):
        fake_llm = FakeLLM(
            '{"action": "no_data", "reply": "新增的库存等数据只覆盖 2026 年上半年，'
            '2025 年没有这些主题的数据，可以改查 2026 年上半年。"}'
        )
        runtime = make_runtime(make_user("boss", None), FakeDWRepository(), fake_llm)
        with patch.object(scope_gate_module, "llm", fake_llm):
            result = asyncio.run(
                scope_gate_module.scope_gate({"query": "去年库存周转率怎么样？"}, runtime)
            )
        self.assertEqual(result["answer_type"], "no_data")

    def test_false_no_data_field_claim_is_overridden_for_bl08(self):
        fake_llm = FakeLLM('{"action": "no_data", "reply": "数仓中没有「不良类型」这个字段，无法回答。"}')
        runtime = make_runtime(make_user("boss", None), FakeDWRepository(), fake_llm)
        with patch.object(scope_gate_module, "llm", fake_llm):
            result = asyncio.run(
                scope_gate_module.scope_gate(
                    {"query": "2026年出的不良品，按不良类型分哪个最多？各类型各多少件？"}, runtime
                )
            )
        self.assertIsNone(result["answer_type"])
        self.assertEqual(len(fake_llm.prompts), 1)
        # 提示词里的字段清单是自动生成的，必须包含 defect_type
        self.assertIn("defect_type", fake_llm.prompts[0])


if __name__ == "__main__":
    unittest.main()
