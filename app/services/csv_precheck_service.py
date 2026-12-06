"""CSV 导入预检报告：行数、空值列、口径冲突（币种混写 / 日期格式异常 / 数值异常）。

只对原始 CSV 文本做静态检查，不访问数据库；导入接口在 dry_run 和 422 响应里都带上它，
让管理员在点「确认导入」之前就能看到汇总。
"""

import csv
import io
import re
from datetime import date

DATE_COLUMNS = (
    "order_date",
    "ship_date",
    "actual_ship_date",
    "plan_done_date",
    "actual_done_date",
)
KNOWN_CURRENCIES = {"USD", "CNY"}
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MAX_CONFLICT_DETAILS = 50


def _txt(value) -> str:
    return str(value).strip() if value is not None else ""


def _valid_date(text: str) -> bool:
    if not _DATE_RE.match(text):
        return False
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


def build_csv_precheck(text: str) -> dict:
    cleaned = (text or "").lstrip("﻿")
    reader = csv.DictReader(io.StringIO(cleaned))
    fieldnames = [f for f in (reader.fieldnames or []) if f is not None]

    rows: list[tuple[int, dict]] = []
    if fieldnames:
        for lineno, row in enumerate(reader, start=2):
            if all(not _txt(v) for v in row.values()):
                continue
            rows.append((lineno, row))

    total_rows = len(rows)
    order_ids: list[str] = []
    order_seen: set[str] = set()
    for _, row in rows:
        oid = _txt(row.get("order_id"))
        if oid and oid not in order_seen:
            order_seen.add(oid)
            order_ids.append(oid)

    empty_columns: list[str] = []
    partial_empty: list[dict] = []
    for col in fieldnames:
        blanks = sum(1 for _, row in rows if not _txt(row.get(col)))
        if total_rows and blanks == total_rows:
            empty_columns.append(col)
        elif blanks:
            partial_empty.append({"column": col, "empty_rows": blanks, "total_rows": total_rows})

    conflicts: list[dict] = []
    counts = {
        "currency_mixed": 0,
        "currency_unknown": 0,
        "date_format": 0,
        "numeric_invalid": 0,
    }

    def add_conflict(kind: str, **extra) -> None:
        counts[kind] = counts.get(kind, 0) + 1
        if len(conflicts) < _MAX_CONFLICT_DETAILS:
            conflicts.append({"type": kind, **extra})

    # 1) 币种：同一合同号内混用多种币种 / 出现未知币种
    if "currency" in fieldnames:
        by_order: dict[str, list[tuple[int, str]]] = {}
        for lineno, row in rows:
            oid = _txt(row.get("order_id"))
            cur = _txt(row.get("currency")).upper()
            if not cur:
                continue
            by_order.setdefault(oid, []).append((lineno, cur))
            if cur not in KNOWN_CURRENCIES:
                add_conflict(
                    "currency_unknown",
                    field="currency",
                    order_id=oid or None,
                    row=lineno,
                    value=cur,
                    message=f"第 {lineno} 行币种「{cur}」不是 USD / CNY",
                )
        for oid, items in by_order.items():
            values = []
            for _, cur in items:
                if cur not in values:
                    values.append(cur)
            if len(values) > 1:
                line_nos = [lineno for lineno, _ in items]
                add_conflict(
                    "currency_mixed",
                    field="currency",
                    order_id=oid or None,
                    rows=line_nos,
                    value=" / ".join(values),
                    message=(
                        f"合同 {oid} 内币种混写：{' / '.join(values)}"
                        f"（第 {'、'.join(str(n) for n in line_nos)} 行）"
                    ),
                )

    # 2) 日期列：必须 YYYY-MM-DD 且是真实存在的日期
    for col in DATE_COLUMNS:
        if col not in fieldnames:
            continue
        for lineno, row in rows:
            value = _txt(row.get(col))
            if not value or _valid_date(value):
                continue
            add_conflict(
                "date_format",
                field=col,
                order_id=_txt(row.get("order_id")) or None,
                row=lineno,
                value=value,
                message=f"第 {lineno} 行「{col}」日期格式异常：{value!r}（要求 YYYY-MM-DD）",
            )

    # 3) 数值列：数量须为正整数，单价须为正数
    for col in ("quantity", "unit_price"):
        if col not in fieldnames:
            continue
        for lineno, row in rows:
            value = _txt(row.get(col))
            if not value:
                continue
            try:
                number = float(value)
            except ValueError:
                add_conflict(
                    "numeric_invalid",
                    field=col,
                    order_id=_txt(row.get("order_id")) or None,
                    row=lineno,
                    value=value,
                    message=f"第 {lineno} 行「{col}」不是数字：{value!r}",
                )
                continue
            if col == "quantity":
                if number <= 0 or abs(number - round(number)) > 1e-9:
                    add_conflict(
                        "numeric_invalid",
                        field=col,
                        order_id=_txt(row.get("order_id")) or None,
                        row=lineno,
                        value=value,
                        message=f"第 {lineno} 行「quantity」须为正整数：{value!r}",
                    )
            elif number <= 0:
                add_conflict(
                    "numeric_invalid",
                    field=col,
                    order_id=_txt(row.get("order_id")) or None,
                    row=lineno,
                    value=value,
                    message=f"第 {lineno} 行「unit_price」须大于 0：{value!r}",
                )

    conflict_count = sum(counts.values())
    if conflict_count:
        conflict_text = f"发现 {conflict_count} 处口径冲突 / 格式异常"
    else:
        conflict_text = "未发现口径冲突"
    empty_text = "空值列：" + ("、".join(empty_columns) if empty_columns else "无")
    summary = (
        f"共 {total_rows} 行 / {len(order_ids)} 份合同；{empty_text}；{conflict_text}"
    )

    return {
        "total_rows": total_rows,
        "order_count": len(order_ids),
        "empty_columns": empty_columns,
        "partial_empty_columns": partial_empty,
        "conflicts": conflicts,
        "conflict_count": conflict_count,
        "conflict_counts": counts,
        "has_conflict": conflict_count > 0,
        "truncated_conflicts": conflict_count > len(conflicts),
        "summary": summary,
    }
