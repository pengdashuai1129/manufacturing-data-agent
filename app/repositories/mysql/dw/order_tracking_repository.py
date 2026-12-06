from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


class OrderTrackingRepository:

    def __init__(self, session: AsyncSession):
        self.session = session

    async def _rows(self, sql: str, **params) -> list[dict[str, Any]]:
        result = await self.session.execute(text(sql), params)
        return [dict(r) for r in result.mappings().all()]

    async def get_order(self, order_id: str) -> dict[str, Any] | None:
        rows = await self._rows(
            """
            SELECT o.order_id, o.customer_id, o.employee_id, o.order_date_id,
                   o.ship_date_id, o.actual_ship_date_id, o.currency, o.contract_type,
                   o.order_status, o.delay_days, o.is_on_time, o.delay_reason,
                   c.customer_name, e.employee_name, e.department
            FROM fact_order o
            LEFT JOIN dim_customer c ON c.customer_id = o.customer_id
            LEFT JOIN dim_employee e ON e.employee_id = o.employee_id
            WHERE o.order_id = :oid
            """,
            oid=order_id,
        )
        return rows[0] if rows else None

    async def get_items(self, order_id: str) -> list[dict[str, Any]]:
        return await self._rows(
            """
            SELECT i.item_id, i.order_id, i.product_id, i.quantity, i.amount,
                   p.product_name
            FROM fact_order_item i
            LEFT JOIN dim_product p ON p.product_id = i.product_id
            WHERE i.order_id = :oid
            ORDER BY i.item_id
            """,
            oid=order_id,
        )

    async def get_production(self, order_id: str) -> list[dict[str, Any]]:
        return await self._rows(
            "SELECT * FROM fact_production WHERE order_id = :oid ORDER BY production_id",
            oid=order_id,
        )

    async def get_materials(self, order_id: str) -> list[dict[str, Any]]:
        return await self._rows(
            "SELECT * FROM fact_production_material WHERE order_id = :oid ORDER BY req_id",
            oid=order_id,
        )

    async def get_receipts(self, order_id: str) -> list[dict[str, Any]]:
        return await self._rows(
            "SELECT * FROM fact_receipt WHERE order_id = :oid "
            "ORDER BY receipt_date_id, receipt_id",
            oid=order_id,
        )

    async def get_receivable(self, order_id: str) -> list[dict[str, Any]]:
        return await self._rows(
            "SELECT * FROM fact_receivable WHERE order_id = :oid "
            "ORDER BY snapshot_date_id DESC, ar_id",
            oid=order_id,
        )

    async def get_employee_department(self, employee_id: str) -> str | None:
        rows = await self._rows(
            "SELECT department FROM dim_employee WHERE employee_id = :eid",
            eid=employee_id,
        )
        return str(rows[0].get("department") or "") or None if rows else None

    @staticmethod
    def _scope_sql(employee_id: str | None, departments: list[str] | None) -> tuple[str, dict]:
        if employee_id:
            return " AND e.employee_id = :scope_eid", {"scope_eid": employee_id}
        if departments:
            names = []
            params = {}
            for idx, dept in enumerate(departments):
                key = f"scope_dept{idx}"
                names.append(f":{key}")
                params[key] = dept
            return f" AND e.department IN ({', '.join(names)})", params
        return "", {}

    async def find_examples(
        self, employee_id: str | None = None, departments: list[str] | None = None
    ) -> dict[str, dict[str, Any] | None]:
        scope, scope_params = self._scope_sql(employee_id, departments)

        prod_rows = await self._rows(
            f"""
            SELECT fo.order_id, MAX(p.delay_days) AS prod_delay,
                   SUM(pm.shortage_qty) AS shortage
            FROM fact_order fo
            JOIN dim_employee e ON e.employee_id = fo.employee_id
            JOIN fact_production p ON p.order_id = fo.order_id AND p.delay_days > 0
            JOIN fact_production_material pm
              ON pm.order_id = fo.order_id AND pm.shortage_qty > 0
            WHERE 1 = 1 {scope}
            GROUP BY fo.order_id
            ORDER BY prod_delay DESC, fo.order_id
            LIMIT 1
            """,
            **scope_params,
        )

        overdue_rows = await self._rows(
            f"""
            SELECT fo.order_id, r.overdue_days, r.outstanding_amount, r.currency,
                   r.aging_bucket
            FROM fact_receivable r
            JOIN fact_order fo ON fo.order_id = r.order_id
            JOIN dim_employee e ON e.employee_id = fo.employee_id
            WHERE r.outstanding_amount > 0
              AND (r.overdue_days > 0 OR (r.aging_bucket IS NOT NULL AND r.aging_bucket <> '未到期'))
              {scope}
            ORDER BY r.overdue_days DESC, r.outstanding_amount DESC, fo.order_id
            LIMIT 1
            """,
            **scope_params,
        )

        open_rows = await self._rows(
            f"""
            SELECT fo.order_id, r.outstanding_amount, r.currency, r.aging_bucket
            FROM fact_receivable r
            JOIN fact_order fo ON fo.order_id = r.order_id
            JOIN dim_employee e ON e.employee_id = fo.employee_id
            WHERE r.outstanding_amount > 0
              AND (r.aging_bucket = '未到期' OR (r.overdue_days = 0 AND r.aging_bucket IS NOT NULL))
              {scope}
            ORDER BY fo.order_id
            LIMIT 1
            """,
            **scope_params,
        )

        paid_rows = await self._rows(
            f"""
            SELECT fo.order_id
            FROM fact_order fo
            JOIN dim_employee e ON e.employee_id = fo.employee_id
            JOIN fact_receipt fr ON fr.order_id = fo.order_id
            LEFT JOIN fact_receivable r ON r.order_id = fo.order_id
            WHERE r.ar_id IS NULL {scope}
            GROUP BY fo.order_id
            ORDER BY fo.order_id
            LIMIT 1
            """,
            **scope_params,
        )

        return {
            "production_shortage": prod_rows[0] if prod_rows else None,
            "overdue_receivable": overdue_rows[0] if overdue_rows else None,
            "open_receivable": open_rows[0] if open_rows else None,
            "paid": paid_rows[0] if paid_rows else None,
        }
