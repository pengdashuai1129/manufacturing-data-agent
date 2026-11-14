import unittest

from app.agent.references import check_mention_permission, resolve_employee_mentions
from app.entities.user import User
from app.services.row_policy import RowPolicyDenied, inject_row_policy

CONTRACT_SQL = (
    "SELECT fo.currency AS 币种, SUM(foi.amount) AS 合同金额 "
    "FROM fact_order fo JOIN fact_order_item foi ON fo.order_id = foi.order_id "
    "GROUP BY fo.currency"
)

EMPLOYEES = [
    {"employee_id": "E001", "employee_name": "陈晓", "department": "业务部", "employee_role": "业务员", "alias": "老A"},
    {"employee_id": "E002", "employee_name": "林悦", "department": "业务部", "employee_role": "业务员", "alias": "小B"},
    {"employee_id": "E007", "employee_name": "何川", "department": "运营部-销售内勤科", "employee_role": "销售内勤", "alias": "小E"},
    {"employee_id": "E012", "employee_name": "高远", "department": "生产部", "employee_role": "生产质检", "alias": "老高"},
]


def make_user(role: str, employee_id: str | None, scope_departments: tuple[str, ...] = ()) -> User:
    return User(
        user_id=employee_id or role,
        username=employee_id or role,
        password_hash="",
        display_name=None,
        role=role,
        employee_id=employee_id,
        status="active",
        scope_departments=scope_departments,
    )


class MultiDepartmentRowPolicyTest(unittest.TestCase):
    def test_single_department_manager_sql_unchanged(self):
        result = inject_row_policy(CONTRACT_SQL, make_user("sales_manager", "E001"))
        self.assertTrue(result.ok)
        self.assertTrue(result.applied)
        self.assertIn("__sec_dept.department = (SELECT department FROM dim_employee", result.sql)
        self.assertNotIn(" IN (", result.sql)

    def test_multi_department_manager_uses_in_affiliation_set(self):
        user = make_user("sales_manager", "E001", ("生产部",))
        result = inject_row_policy(CONTRACT_SQL, user)
        self.assertTrue(result.ok)
        self.assertTrue(result.applied)
        self.assertIn(
            "__sec_dept.department IN ((SELECT department FROM dim_employee "
            "WHERE employee_id = 'E001'), '生产部')",
            result.sql,
        )
        self.assertNotIn("运营部", result.sql)
        self.assertIn("生产部", result.note)

    def test_multi_department_filter_excludes_third_department(self):
        # 归属集合里只有自身部门（子查询）与第二归属，第三个部门不在 IN 列表中
        result = inject_row_policy(CONTRACT_SQL, make_user("sales_manager", "E001", ("生产部",)))
        self.assertNotIn("运营部-销售内勤科", result.sql)
        self.assertNotIn("'运营部", result.sql)
        self.assertEqual(result.sql.count("__sec_dept.department IN ("), 1)

    def test_salesman_single_owner_behavior_unchanged(self):
        result = inject_row_policy(CONTRACT_SQL, make_user("salesman", "E002"))
        self.assertTrue(result.ok)
        self.assertIn("fo.employee_id = 'E002'", result.sql)

    def test_malformed_extra_department_is_rejected(self):
        user = make_user("sales_manager", "E001", ("生产部') OR 1=1 --",))
        result = inject_row_policy(CONTRACT_SQL, user)
        self.assertFalse(result.ok)
        self.assertIn("格式异常", result.reason)

    def test_unowned_table_still_rejected_for_multi_department_manager(self):
        sql = "SELECT SUM(amount) FROM fact_purchase_order"
        result = inject_row_policy(sql, make_user("sales_manager", "E001", ("生产部",)))
        self.assertFalse(result.ok)
        self.assertIn("无权查看", result.reason)


class MultiDepartmentMentionPermissionTest(unittest.TestCase):
    def test_manager_can_mention_own_and_second_department(self):
        user = make_user("sales_manager", "E001", ("生产部",))
        own = resolve_employee_mentions("小B上季度合同额", EMPLOYEES)
        second = resolve_employee_mentions("老高上季度合同额", EMPLOYEES)
        check_mention_permission(user, own, EMPLOYEES)
        check_mention_permission(user, second, EMPLOYEES)

    def test_manager_cannot_mention_third_department(self):
        user = make_user("sales_manager", "E001", ("生产部",))
        mentions = resolve_employee_mentions("小E上季度合同额", EMPLOYEES)
        with self.assertRaises(RowPolicyDenied) as ctx:
            check_mention_permission(user, mentions, EMPLOYEES)
        self.assertIn("归属部门", str(ctx.exception))
        self.assertIn("生产部", str(ctx.exception))

    def test_single_department_manager_still_blocked_for_second_department(self):
        mentions = resolve_employee_mentions("老高上季度合同额", EMPLOYEES)
        with self.assertRaises(RowPolicyDenied):
            check_mention_permission(make_user("sales_manager", "E001"), mentions, EMPLOYEES)


if __name__ == "__main__":
    unittest.main()
