import asyncio
import unittest

from app.agent.join_guard import find_fanout_risks, find_invalid_join_keys
from app.agent.nodes.correct_sql import SQLCorrectionError, correct_sql_with_retry
from app.agent.nodes.validate_sql import deterministic_sql_error

BL29_QUERY = "我今年上半年名下客户的回款金额一共是多少？"
BL29_WRONG_JOIN_SQL = (
    "SELECT fr.currency AS 币种, SUM(fr.amount) AS 回款金额 "
    "FROM fact_receipt fr JOIN fact_order fo ON fr.customer_id = fo.customer_id "
    "WHERE fo.employee_id = 'E002' GROUP BY fr.currency ORDER BY fr.currency"
)
BL29_GOOD_SQL = (
    "SELECT fr.currency AS 币种, ROUND(SUM(fr.amount), 2) AS 回款金额 "
    "FROM fact_receipt fr JOIN fact_order fo ON fr.order_id = fo.order_id "
    "WHERE fo.employee_id = 'E002' AND fr.receipt_date_id BETWEEN 20260101 AND 20260630 "
    "GROUP BY fr.currency ORDER BY fr.currency"
)


class JoinGuardTest(unittest.TestCase):
    def test_bl29_wrong_join_key_is_rejected(self):
        issues = find_invalid_join_keys(BL29_WRONG_JOIN_SQL)
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].left_table, "fact_receipt")
        self.assertEqual(issues[0].left_column, "customer_id")
        self.assertEqual(issues[0].right_table, "fact_order")
        self.assertEqual(issues[0].left_fk_target, "dim_customer")

        error = deterministic_sql_error(BL29_QUERY, BL29_WRONG_JOIN_SQL)
        self.assertIsNotNone(error)
        self.assertIn("JOIN 关联键", error)
        self.assertIn("fact_receipt.customer_id", error)
        self.assertIn("dim_customer", error)

    def test_bl29_good_join_key_passes(self):
        self.assertEqual(find_invalid_join_keys(BL29_GOOD_SQL), [])
        self.assertIsNone(deterministic_sql_error(BL29_QUERY, BL29_GOOD_SQL))

    def test_customer_id_join_to_dim_customer_is_valid(self):
        sql = (
            "SELECT dc.customer_name, SUM(fr.amount) FROM fact_receipt fr "
            "JOIN dim_customer dc ON fr.customer_id = dc.customer_id "
            "GROUP BY fr.currency, dc.customer_name"
        )
        self.assertEqual(find_invalid_join_keys(sql), [])

    def test_multi_table_valid_joins_pass(self):
        sql = (
            "SELECT e.employee_name, fo.currency, SUM(foi.amount) FROM fact_order fo "
            "JOIN fact_order_item foi ON fo.order_id = foi.order_id "
            "JOIN dim_employee e ON fo.employee_id = e.employee_id "
            "JOIN dim_date d ON fo.order_date_id = d.date_id "
            "GROUP BY e.employee_name, fo.currency"
        )
        self.assertEqual(find_invalid_join_keys(sql), [])

    def test_fanout_parent_aggregate_without_distinct_is_flagged(self):
        sql = (
            "SELECT COUNT(fo.order_id) AS 合同数, SUM(foi.amount) AS 金额 "
            "FROM fact_order fo JOIN fact_order_item foi ON fo.order_id = foi.order_id "
            "WHERE fo.currency = 'CNY'"
        )
        risks = find_fanout_risks(sql)
        self.assertTrue(any("fo.order_id" in risk for risk in risks))

        fixed = sql.replace("COUNT(fo.order_id)", "COUNT(DISTINCT fo.order_id)")
        self.assertEqual(find_fanout_risks(fixed), [])

    def test_fanout_sibling_child_tables_aggregate_is_flagged(self):
        sql = (
            "SELECT SUM(foi.amount) AS 金额, SUM(fr.amount) AS 回款 FROM fact_order fo "
            "JOIN fact_order_item foi ON fo.order_id = foi.order_id "
            "JOIN fact_receipt fr ON fr.order_id = fo.order_id "
            "GROUP BY fo.currency"
        )
        risks = find_fanout_risks(sql)
        self.assertTrue(any("多个子表" in risk for risk in risks))


class FakeDWRepository:
    def __init__(self):
        self.validated: list[str] = []

    async def validate(self, sql: str) -> None:
        self.validated.append(sql)
        if "NOT_A_COLUMN" in sql:
            raise Exception("Unknown column 'NOT_A_COLUMN' in 'where clause'")


class FakeLLM:
    def __init__(self, outputs: list[str]):
        self.outputs = list(outputs)
        self.payloads: list[dict] = []

    async def __call__(self, payload: dict) -> str:
        self.payloads.append(payload)
        return self.outputs.pop(0)


class CorrectSQLRetryTest(unittest.TestCase):
    def _values(self):
        return {
            "table_infos": "tables",
            "metric_infos": "metrics",
            "date_info": "date",
            "db_info": "db",
            "query_hints": "（无）",
            "query": BL29_QUERY,
        }

    def test_wrong_join_correction_is_rejected_and_retried(self):
        fake_llm = FakeLLM([BL29_WRONG_JOIN_SQL, BL29_GOOD_SQL])
        fake_dw = FakeDWRepository()

        result = asyncio.run(
            correct_sql_with_retry(
                values=self._values(),
                sql="SELECT dc.employee_id FROM fact_receipt fr JOIN dim_customer dc ON fr.customer_id = dc.customer_id",
                error="Unknown column 'dc.employee_id' in 'where clause'",
                query=BL29_QUERY,
                dw_mysql_repository=fake_dw,
                call_llm=fake_llm,
            )
        )

        self.assertEqual(result, BL29_GOOD_SQL)
        self.assertEqual(len(fake_llm.payloads), 2)
        # 第二次纠错必须拿到「JOIN 关联键与外键不一致」的复检错误
        self.assertIn("JOIN 关联键", fake_llm.payloads[1]["error"])
        self.assertIn("fact_receipt.customer_id", fake_llm.payloads[1]["error"])
        # 第一次生成的错误关联 SQL 不会被当作通过
        self.assertEqual(fake_dw.validated, [BL29_GOOD_SQL])

    def test_all_attempts_invalid_raises_error(self):
        fake_llm = FakeLLM([BL29_WRONG_JOIN_SQL, BL29_WRONG_JOIN_SQL, BL29_WRONG_JOIN_SQL])
        fake_dw = FakeDWRepository()

        with self.assertRaises(SQLCorrectionError):
            asyncio.run(
                correct_sql_with_retry(
                    values=self._values(),
                    sql="SELECT dc.employee_id FROM fact_receipt fr JOIN dim_customer dc ON fr.customer_id = dc.customer_id",
                    error="Unknown column 'dc.employee_id' in 'where clause'",
                    query=BL29_QUERY,
                    dw_mysql_repository=fake_dw,
                    call_llm=fake_llm,
                    max_attempts=3,
                )
            )
        self.assertEqual(len(fake_llm.payloads), 3)
        self.assertEqual(fake_dw.validated, [])  # 错误关联 SQL 从未放行到 EXPLAIN / 执行


if __name__ == "__main__":
    unittest.main()
