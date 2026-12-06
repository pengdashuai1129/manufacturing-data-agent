import asyncio
import unittest
from datetime import date

from app.entities.user import (
    ROLE_ADMIN,
    ROLE_BOSS,
    ROLE_SALESMAN,
    ROLE_SALES_MANAGER,
    User,
)
from app.services.order_tracking_service import (
    OrderTrackingService,
    build_timeline,
    tracking_permission,
)


def make_user(role, employee_id=None, scope_departments=()):
    return User(
        user_id="u1",
        username="tester",
        password_hash="x",
        display_name="tester",
        role=role,
        employee_id=employee_id,
        status="active",
        scope_departments=scope_departments,
    )


BASE_ORDER = {
    "order_id": "X-001",
    "customer_id": "C1",
    "customer_name": "测试客户",
    "employee_id": "E1",
    "employee_name": "张三",
    "department": "销售一部",
    "order_date_id": 20260301,
    "ship_date_id": 20260401,
    "actual_ship_date_id": 20260405,
    "currency": "USD",
    "contract_type": "标准合同",
    "order_status": "已发货",
    "delay_days": 4,
    "is_on_time": "否",
    "delay_reason": "客户改单",
}
ITEMS = [{"item_id": 1, "product_name": "A", "quantity": 10, "amount": 1000}]


class BuildTimelineTest(unittest.TestCase):

    def test_delayed_order_with_production_and_overdue_receivable(self):
        order = dict(BASE_ORDER)
        production = [
            {
                "production_id": 1,
                "plan_done_date_id": 20260320,
                "actual_done_date_id": 20260325,
                "delay_days": 5,
                "delay_reason": "原材料到货延迟",
            },
            {
                "production_id": 2,
                "plan_done_date_id": 20260322,
                "actual_done_date_id": 20260322,
                "delay_days": 0,
                "delay_reason": None,
            },
        ]
        materials = [
            {"required_qty": 100, "issued_qty": 80, "shortage_qty": 20,
             "kitting_status": "缺料", "shortage_reason": "采购未到货"},
            {"required_qty": 50, "issued_qty": 50, "shortage_qty": 0,
             "kitting_status": "齐套", "shortage_reason": None},
        ]
        receipts = [{"receipt_id": 1, "receipt_date_id": 20260410, "amount": 600}]
        receivable = [{
            "ar_id": 1,
            "snapshot_date_id": 20260630,
            "invoice_amount": 1000,
            "received_amount": 600,
            "outstanding_amount": 400,
            "due_date_id": 20260501,
            "overdue_days": 60,
            "aging_bucket": "逾期31-60天",
            "currency": "USD",
        }]
        tl = build_timeline(
            order, ITEMS, production, materials, receipts, receivable,
            today=date(2026, 7, 1),
        )
        self.assertEqual([s["key"] for s in tl["stages"]],
                         ["order", "production", "shipping", "receipt"])
        self.assertEqual(tl["stages"][0]["date"], "2026-03-01")
        self.assertEqual(tl["stages"][0]["delayed"], False)

        prod = tl["stages"][1]
        self.assertTrue(prod["delayed"])
        self.assertEqual(prod["delay_days"], 5)
        self.assertEqual(prod["status"], "延期完工")
        self.assertEqual(prod["attribution"]["delay_reason"], "原材料到货延迟")
        self.assertEqual(prod["attribution"]["kitting_rate_pct"], 86.67)
        self.assertEqual(prod["attribution"]["kitting_status"], "缺料")
        self.assertEqual(prod["attribution"]["shortage_qty"], 20)
        self.assertEqual(prod["date"], "2026-03-25")

        ship = tl["stages"][2]
        self.assertTrue(ship["delayed"])
        self.assertEqual(ship["delay_days"], 4)
        self.assertEqual(ship["date"], "2026-04-05")
        self.assertEqual(ship["planned_date"], "2026-04-01")
        self.assertEqual(ship["attribution"]["delay_reason"], "客户改单")

        rec = tl["stages"][3]
        self.assertTrue(rec["delayed"])
        self.assertEqual(rec["status"], "逾期未回款")
        self.assertEqual(rec["delay_days"], 60)
        self.assertEqual(rec["attribution"]["aging_bucket"], "逾期31-60天")
        self.assertEqual(rec["attribution"]["outstanding_amount"], 400.0)
        self.assertEqual(rec["date"], "2026-04-10")

        self.assertTrue(tl["has_delay"])
        self.assertEqual(tl["delayed_nodes"], ["生产", "发货", "回款"])
        self.assertIn("生产延期 5 天", tl["summary"])
        self.assertIn("齐套率 86.67%", tl["summary"])
        self.assertIn("回款逾期 60 天", tl["summary"])

    def test_on_time_chain_with_open_receivable(self):
        order = dict(BASE_ORDER)
        order.update({
            "actual_ship_date_id": 20260330,
            "delay_days": -2,
            "is_on_time": "是",
            "delay_reason": None,
        })
        production = [{
            "plan_done_date_id": 20260320,
            "actual_done_date_id": 20260318,
            "delay_days": -2,
            "delay_reason": None,
        }]
        receivable = [{
            "snapshot_date_id": 20260630,
            "invoice_amount": 1000,
            "received_amount": 500,
            "outstanding_amount": 500,
            "due_date_id": 20260720,
            "overdue_days": 0,
            "aging_bucket": "未到期",
        }]
        tl = build_timeline(
            order, ITEMS, production, [], [], receivable,
            today=date(2026, 7, 1),
        )
        self.assertFalse(tl["has_delay"])
        self.assertEqual(tl["stages"][1]["status"], "按期完工")
        self.assertEqual(tl["stages"][2]["status"], "按期发货")
        self.assertEqual(tl["stages"][3]["status"], "部分回款（余款未到期）")
        self.assertEqual(tl["stages"][3]["delayed"], False)
        self.assertEqual(tl["summary"], "全链路未发现延期节点")

    def test_paid_without_receivable(self):
        order = dict(BASE_ORDER)
        order.update({"actual_ship_date_id": 20260330, "delay_days": 0, "delay_reason": None})
        receipts = [
            {"receipt_date_id": 20260401, "amount": 400},
            {"receipt_date_id": 20260415, "amount": 600},
        ]
        tl = build_timeline(order, ITEMS, [], [], receipts, [], today=date(2026, 7, 1))
        rec = tl["stages"][3]
        self.assertEqual(rec["status"], "已回款（无应收挂账）")
        self.assertFalse(rec["delayed"])
        self.assertEqual(rec["date"], "2026-04-15")
        self.assertEqual(rec["facts"]["receipt_total"], 1000.0)

    def test_production_overdue_not_finished_and_shortage_attribution(self):
        order = dict(BASE_ORDER)
        order.update({"actual_ship_date_id": None, "delay_days": 0, "delay_reason": None})
        production = [{
            "plan_done_date_id": 20260601,
            "actual_done_date_id": None,
            "delay_days": 0,
            "delay_reason": "车间排产满",
        }]
        materials = [{
            "required_qty": 10, "issued_qty": 7, "shortage_qty": 3,
            "kitting_status": "缺料", "shortage_reason": "采购未到货",
        }]
        tl = build_timeline(
            order, ITEMS, production, materials, [], [],
            today=date(2026, 7, 1),
        )
        prod = tl["stages"][1]
        self.assertTrue(prod["delayed"])
        self.assertEqual(prod["status"], "生产逾期未完工")
        self.assertEqual(prod["delay_days"], 30)
        self.assertEqual(prod["attribution"]["kitting_rate_pct"], 70.0)
        self.assertEqual(prod["attribution"]["delay_reason"], "车间排产满")
        # ship_date 2026-04-01 already passed, actual missing -> overdue shipping
        ship = tl["stages"][2]
        self.assertTrue(ship["delayed"])
        self.assertEqual(ship["status"], "逾期未发货")
        self.assertEqual(ship["delay_days"], 91)
        # no production-less order should still show 4 stages

    def test_order_without_production_or_receipt_is_still_four_stages(self):
        order = dict(BASE_ORDER)
        order.update({"actual_ship_date_id": None, "ship_date_id": 20260801, "delay_days": 0})
        tl = build_timeline(order, ITEMS, [], [], [], [], today=date(2026, 7, 1))
        self.assertEqual(len(tl["stages"]), 4)
        self.assertEqual(tl["stages"][1]["status"], "无生产指令")
        self.assertFalse(tl["stages"][1]["delayed"])
        self.assertEqual(tl["stages"][2]["status"], "待发货")
        self.assertEqual(tl["stages"][3]["status"], "无回款数据")


class TrackingPermissionTest(unittest.TestCase):

    def setUp(self):
        self.order = dict(BASE_ORDER)  # E1 / 销售一部

    def test_admin_and_boss_see_all(self):
        self.assertTrue(tracking_permission(make_user(ROLE_ADMIN), self.order, None)[0])
        self.assertTrue(tracking_permission(make_user(ROLE_BOSS), self.order, None)[0])

    def test_salesman_own_only(self):
        ok, _ = tracking_permission(make_user(ROLE_SALESMAN, "E1"), self.order, "销售一部")
        self.assertTrue(ok)
        ok, reason = tracking_permission(make_user(ROLE_SALESMAN, "E2"), self.order, "销售一部")
        self.assertFalse(ok)
        self.assertIn("自己名下", reason)

    def test_manager_department_and_scope(self):
        ok, _ = tracking_permission(
            make_user(ROLE_SALES_MANAGER, "E9"), self.order, "销售一部"
        )
        self.assertTrue(ok)
        ok, _ = tracking_permission(
            make_user(ROLE_SALES_MANAGER, "E9", ("销售一部",)), self.order, "销售二部"
        )
        self.assertTrue(ok)
        ok, reason = tracking_permission(
            make_user(ROLE_SALES_MANAGER, "E9"), self.order, "销售二部"
        )
        self.assertFalse(ok)
        self.assertIn("归属部门", reason)

    def test_restricted_without_employee_id_denied(self):
        ok, _ = tracking_permission(make_user(ROLE_SALESMAN, None), self.order, None)
        self.assertFalse(ok)


class FakeRepo:
    def __init__(self, order=None):
        self.order = order
        self.items = ITEMS
        self.production = []
        self.materials = []
        self.receipts = []
        self.receivable = []
        self.my_department = "销售一部"
        self.example_rows = {}

    async def get_order(self, order_id):
        return self.order if self.order and self.order["order_id"] == order_id else None

    async def get_items(self, order_id):
        return self.items

    async def get_production(self, order_id):
        return self.production

    async def get_materials(self, order_id):
        return self.materials

    async def get_receipts(self, order_id):
        return self.receipts

    async def get_receivable(self, order_id):
        return self.receivable

    async def get_employee_department(self, employee_id):
        return self.my_department

    async def find_examples(self, employee_id=None, departments=None):
        return self.example_rows


class ServiceTest(unittest.TestCase):

    def test_not_found_and_forbidden(self):
        repo = FakeRepo(order=dict(BASE_ORDER))
        svc = OrderTrackingService(repo)
        with self.assertRaises(Exception) as ctx:
            asyncio.run(svc.get_timeline("NOPE", make_user(ROLE_ADMIN)))
        self.assertEqual(type(ctx.exception).__name__, "TrackingNotFound")
        with self.assertRaises(Exception) as ctx:
            asyncio.run(svc.get_timeline("X-001", make_user(ROLE_SALESMAN, "E2")))
        self.assertEqual(type(ctx.exception).__name__, "TrackingForbidden")

    def test_examples_dedup_and_content(self):
        repo = FakeRepo()
        repo.example_rows = {
            "production_shortage": {"order_id": "A", "prod_delay": 15, "shortage": 838},
            "overdue_receivable": {"order_id": "B", "overdue_days": 39,
                                   "outstanding_amount": 1000, "currency": "CNY",
                                   "aging_bucket": "逾期31-60天"},
            "open_receivable": {"order_id": "C", "outstanding_amount": 200, "currency": "USD"},
            "paid": {"order_id": "B"},
        }
        svc = OrderTrackingService(repo)
        examples = asyncio.run(svc.get_examples(make_user(ROLE_ADMIN)))
        self.assertEqual([e["order_id"] for e in examples], ["A", "B", "C"])
        self.assertIn("生产延期 15 天", examples[0]["label"])
        self.assertIn("逾期 39 天", examples[1]["label"])


if __name__ == "__main__":
    unittest.main()
