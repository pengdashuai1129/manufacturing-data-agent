
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


def json_safe_value(value):
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, timedelta):
        return str(value)
    if isinstance(value, (bytes, bytearray)):
        return value.decode("utf-8", errors="replace")
    return value


class DWMySQLRepository:

    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_column_types(self, table_name: str) -> dict[str, str]:
        sql = f"show columns from {table_name}"
        result = await self.session.execute(text(sql))
        return {row.Field: row.Type for row in result.all()}

    async def get_column_values(
        self, table_name: str, column_name: str, limit: int = 10
    ) -> list:
        sql = f"select distinct {column_name} from {table_name} limit {limit}"
        result = await self.session.execute(text(sql))
        return [json_safe_value(v) for v in result.scalars().all()]

    async def list_employees(self) -> list[dict]:
        sql = (
            "select employee_id, employee_name, alias, department, employee_role "
            "from dim_employee"
        )
        result = await self.session.execute(text(sql))
        return [dict(row) for row in result.mappings().all()]

    async def get_date_coverage(self) -> dict[str, dict]:
        """各事实表关键日期列的真实 min / max（date_id，形如 20261008）。"""

        specs = [
            ("order_date", "fact_order", "order_date_id"),
            ("quote_date", "fact_quotation", "quote_date_id"),
            ("sample_date", "fact_sample", "sample_date_id"),
            ("plan_done_date", "fact_production", "plan_done_date_id"),
            ("actual_done_date", "fact_production", "actual_done_date_id"),
            ("process_done_date", "fact_production_process", "process_done_date_id"),
            ("purchase_order_date", "fact_purchase_order", "order_date_id"),
            ("purchase_arrival_date", "fact_purchase_order", "actual_arrival_date_id"),
            ("material_required_date", "fact_production_material", "required_date_id"),
            ("inventory_flow_date", "fact_inventory_flow", "flow_date_id"),
            ("inventory_snapshot_date", "fact_inventory_balance", "snapshot_date_id"),
            ("receipt_date", "fact_receipt", "receipt_date_id"),
            ("receivable_snapshot_date", "fact_receivable", "snapshot_date_id"),
        ]
        parts = [
            f"select '{key}' as k, min({col}) as min_id, max({col}) as max_id "
            f"from {table} where {col} is not null and {col} > 0"
            for key, table, col in specs
        ]
        result = await self.session.execute(text(" union all ".join(parts)))
        coverage: dict[str, dict] = {}
        for row in result.mappings().all():
            coverage[row["k"]] = {
                "min": int(row["min_id"]) if row["min_id"] is not None else None,
                "max": int(row["max_id"]) if row["max_id"] is not None else None,
            }
        return coverage

    async def get_db_info(self) -> dict[str, str]:
        sql = "select version()"
        result = await self.session.execute(text(sql))
        version = result.scalar()
        dialect = self.session.bind.dialect.name
        return {"dialect": dialect, "version": version}

    async def validate(self, sql: str) -> None:
        explain_sql = f"explain {sql}"
        await self.session.execute(text(explain_sql))

    async def run(self, sql: str) -> list[dict]:
        result = await self.session.execute(text(sql))
        return [dict(row) for row in result.mappings().fetchall()]
