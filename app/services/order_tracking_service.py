"""订单全链路追踪：把合同、生产、发货、回款四段事实合成一条时间线。

纯函数 build_timeline 负责组装与延期归因，Service 负责取数与权限校验：
- 管理员 / 老板：可看全部合同；
- 业务主管：仅归属部门（本部门 + 附加部门）业务员的合同；
- 业务员：仅本人名下合同。
"""

from datetime import date
from decimal import Decimal

from app.entities.user import ROLE_SALESMAN, User


class TrackingNotFound(Exception):
    pass


class TrackingForbidden(Exception):
    pass


def _to_int(value) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _to_float(value) -> float | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return float(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _id_to_iso(value) -> str | None:
    n = _to_int(value)
    if n is None or len(str(n)) != 8:
        return None
    s = str(n)
    return f"{s[0:4]}-{s[4:6]}-{s[6:8]}"


def _to_date(value) -> date | None:
    iso = _id_to_iso(value)
    if not iso:
        return None
    try:
        return date.fromisoformat(iso)
    except ValueError:
        return None


def _money(amount, currency: str) -> str:
    if amount is None:
        return "—"
    return f"{float(amount):,.2f} {currency}".strip()


def _stage(
    key: str,
    label: str,
    status: str,
    date_iso: str | None,
    planned_date: str | None,
    delayed: bool,
    delay_days: int,
    attribution: dict,
    detail: str,
    facts: dict,
) -> dict:
    return {
        "key": key,
        "label": label,
        "status": status,
        "date": date_iso,
        "planned_date": planned_date,
        "delayed": delayed,
        "delay_days": delay_days,
        "attribution": attribution,
        "detail": detail,
        "facts": facts,
    }


def build_timeline(
    order: dict,
    items: list[dict] | None = None,
    production: list[dict] | None = None,
    materials: list[dict] | None = None,
    receipts: list[dict] | None = None,
    receivable: list[dict] | None = None,
    today: date | None = None,
) -> dict:
    today = today or date.today()
    items = items or []
    production = production or []
    materials = materials or []
    receipts = receipts or []
    receivable = receivable or []

    order_id = order.get("order_id")
    currency = str(order.get("currency") or "").strip()
    total_amount = round(sum(_to_float(i.get("amount")) or 0 for i in items), 2)

    # ---- 1. 下单 ----
    order_date_iso = _id_to_iso(order.get("order_date_id"))
    order_stage = _stage(
        key="order",
        label="下单",
        status="已下单",
        date_iso=order_date_iso,
        planned_date=None,
        delayed=False,
        delay_days=0,
        attribution={},
        detail=(
            f"客户 {order.get('customer_name') or '—'}（{order.get('customer_id') or '—'}）"
            f"｜业务员 {order.get('employee_name') or '—'}（{order.get('employee_id') or '—'}）"
            f"｜{_money(total_amount, currency)}"
            f"｜{order.get('contract_type') or '—'}"
            f"｜{order.get('order_status') or '—'}"
        ),
        facts={
            "customer_id": order.get("customer_id"),
            "customer_name": order.get("customer_name"),
            "employee_id": order.get("employee_id"),
            "employee_name": order.get("employee_name"),
            "department": order.get("department"),
            "currency": currency,
            "amount": total_amount,
            "contract_type": order.get("contract_type"),
            "order_status": order.get("order_status"),
            "item_count": len(items),
        },
    )

    # ---- 2. 生产 ----
    material_info: dict = {"has_material": bool(materials)}
    if materials:
        required = sum(_to_float(m.get("required_qty")) or 0 for m in materials)
        issued = sum(_to_float(m.get("issued_qty")) or 0 for m in materials)
        shortage = sum(_to_float(m.get("shortage_qty")) or 0 for m in materials)
        kitting_rate = round(issued / required, 4) if required > 0 else None
        kitting_pct = round(issued / required * 100, 2) if required > 0 else None
        kitting_status = "缺料" if any(
            (m.get("kitting_status") == "缺料") or ((_to_float(m.get("shortage_qty")) or 0) > 0)
            for m in materials
        ) else "齐套"
        shortage_reasons = list(dict.fromkeys(
            str(m.get("shortage_reason"))
            for m in materials
            if m.get("shortage_reason")
        ))
        material_info.update({
            "kitting_rate": kitting_rate,
            "kitting_rate_pct": kitting_pct,
            "kitting_status": kitting_status,
            "required_qty": int(required),
            "issued_qty": int(issued),
            "shortage_qty": int(shortage),
            "shortage_reasons": shortage_reasons,
        })

    if not production:
        production_stage = _stage(
            key="production",
            label="生产",
            status="无生产指令",
            date_iso=None,
            planned_date=None,
            delayed=False,
            delay_days=0,
            attribution={},
            detail="该合同没有生产指令（配件订单或尚未下达生产）",
            facts={"production_count": 0, **material_info},
        )
    else:
        plans = [p.get("plan_done_date_id") for p in production if p.get("plan_done_date_id")]
        actuals = [p.get("actual_done_date_id") for p in production if p.get("actual_done_date_id")]
        plan_iso = _id_to_iso(max(plans)) if plans else None
        actual_iso = _id_to_iso(max(actuals)) if actuals else None
        all_done = len(actuals) == len(production)
        row_delays: list[int] = []
        reasons: list[str] = []
        for p in production:
            plan_d = _to_date(p.get("plan_done_date_id"))
            actual_d = _to_date(p.get("actual_done_date_id"))
            stored_delay = _to_int(p.get("delay_days")) or 0
            if actual_d is not None:
                computed = max(0, (actual_d - plan_d).days) if plan_d else 0
                delay = max(computed, stored_delay)
                if delay > 0:
                    row_delays.append(delay)
                    if p.get("delay_reason"):
                        reasons.append(str(p.get("delay_reason")))
            elif plan_d is not None and plan_d < today:
                row_delays.append((today - plan_d).days)
                if p.get("delay_reason"):
                    reasons.append(str(p.get("delay_reason")))
        delay_days = max(row_delays) if row_delays else 0
        delayed = delay_days > 0

        if all_done:
            status = "延期完工" if delayed else "按期完工"
            node_date = actual_iso
        else:
            done_count = len(actuals)
            if delayed:
                status = "生产逾期未完工" if done_count == 0 else f"生产中（{done_count}/{len(production)} 已完工，其余逾期）"
            else:
                status = f"生产中（{done_count}/{len(production)} 已完工）" if done_count else "生产中"
            node_date = None

        attribution: dict = {}
        if delayed:
            attribution["delay_days"] = delay_days
            attribution["delay_reason"] = (
                "、".join(dict.fromkeys(reasons))
                or ("尚未完工，已超过计划完工日" if not all_done else "未填生产延期原因")
            )
            if material_info.get("has_material"):
                attribution["kitting_rate_pct"] = material_info["kitting_rate_pct"]
                attribution["kitting_status"] = material_info["kitting_status"]
                attribution["shortage_qty"] = material_info["shortage_qty"]
                if material_info["shortage_reasons"]:
                    attribution["shortage_reasons"] = "、".join(material_info["shortage_reasons"])

        detail = (
            f"生产指令 {len(production)} 张；计划完工 {plan_iso or '—'}，实际完工 {actual_iso or '—'}"
        )
        if material_info.get("has_material"):
            detail += (
                f"；齐套率 {material_info['kitting_rate_pct']}%"
                f"（{material_info['kitting_status']}，缺料 {material_info['shortage_qty']} 件）"
            )
        if delayed:
            detail += f"；延期 {delay_days} 天"
        production_stage = _stage(
            key="production",
            label="生产",
            status=status,
            date_iso=node_date,
            planned_date=plan_iso,
            delayed=delayed,
            delay_days=delay_days,
            attribution=attribution,
            detail=detail,
            facts={
                "production_count": len(production),
                "completed_count": len(actuals),
                "plan_done_date": plan_iso,
                "actual_done_date": actual_iso,
                **material_info,
            },
        )

    # ---- 3. 发货 ----
    ship_plan_d = _to_date(order.get("ship_date_id"))
    ship_actual_d = _to_date(order.get("actual_ship_date_id"))
    ship_plan_iso = _id_to_iso(order.get("ship_date_id"))
    ship_actual_iso = _id_to_iso(order.get("actual_ship_date_id"))
    stored_ship_delay = _to_int(order.get("delay_days")) or 0
    if ship_actual_d is not None:
        computed = max(0, (ship_actual_d - ship_plan_d).days) if ship_plan_d else 0
        delay_days = max(computed, stored_ship_delay)
        delayed = delay_days > 0
        attribution = {}
        if delayed:
            attribution = {
                "delay_days": delay_days,
                "delay_reason": order.get("delay_reason") or "未填延期原因",
            }
        detail = f"实际发货 {ship_actual_iso}，承诺交期 {ship_plan_iso or '—'}"
        if delayed:
            detail += f"，延期 {delay_days} 天"
        shipping_stage = _stage(
            key="shipping",
            label="发货",
            status="延期发货" if delayed else "按期发货",
            date_iso=ship_actual_iso,
            planned_date=ship_plan_iso,
            delayed=delayed,
            delay_days=delay_days,
            attribution=attribution,
            detail=detail,
            facts={
                "ship_date": ship_plan_iso,
                "actual_ship_date": ship_actual_iso,
                "delay_reason": order.get("delay_reason"),
            },
        )
    elif ship_plan_d is not None:
        if ship_plan_d < today:
            delay_days = (today - ship_plan_d).days
            linked_reason = order.get("delay_reason") or "已过承诺交期仍未发货"
            shipping_stage = _stage(
                key="shipping",
                label="发货",
                status="逾期未发货",
                date_iso=None,
                planned_date=ship_plan_iso,
                delayed=True,
                delay_days=delay_days,
                attribution={"delay_days": delay_days, "delay_reason": linked_reason},
                detail=(
                    f"承诺交期 {ship_plan_iso}，截至 {today.isoformat()} 仍未发货，"
                    f"已逾期 {delay_days} 天"
                ),
                facts={
                    "ship_date": ship_plan_iso,
                    "actual_ship_date": None,
                    "delay_reason": order.get("delay_reason"),
                },
            )
        else:
            shipping_stage = _stage(
                key="shipping",
                label="发货",
                status="待发货",
                date_iso=None,
                planned_date=ship_plan_iso,
                delayed=False,
                delay_days=0,
                attribution={},
                detail=f"承诺交期 {ship_plan_iso}，尚未到交期",
                facts={
                    "ship_date": ship_plan_iso,
                    "actual_ship_date": None,
                    "delay_reason": order.get("delay_reason"),
                },
            )
    else:
        shipping_stage = _stage(
            key="shipping",
            label="发货",
            status="无交期",
            date_iso=None,
            planned_date=None,
            delayed=False,
            delay_days=0,
            attribution={},
            detail="合同未填承诺交期",
            facts={"ship_date": None, "actual_ship_date": None},
        )

    # ---- 4. 回款 ----
    receipt_dates = [r.get("receipt_date_id") for r in receipts if r.get("receipt_date_id")]
    last_receipt_iso = _id_to_iso(max(receipt_dates)) if receipt_dates else None
    receipt_total = round(sum(_to_float(r.get("amount")) or 0 for r in receipts), 2)
    ar = receivable[0] if receivable else None
    if ar is not None:
        invoice_amount = _to_float(ar.get("invoice_amount"))
        received_amount = _to_float(ar.get("received_amount"))
        outstanding = _to_float(ar.get("outstanding_amount")) or 0.0
        overdue_days = _to_int(ar.get("overdue_days")) or 0
        bucket = ar.get("aging_bucket")
        due_iso = _id_to_iso(ar.get("due_date_id"))
        delayed = outstanding > 0 and (
            overdue_days > 0 or (bool(bucket) and bucket != "未到期")
        )
        attribution = {}
        if outstanding <= 0:
            status = "已结清"
        elif delayed:
            if overdue_days <= 0:
                due_d = _to_date(ar.get("due_date_id"))
                if due_d is not None and due_d < today:
                    overdue_days = (today - due_d).days
            status = "逾期未回款"
            attribution = {
                "delay_days": overdue_days,
                "overdue_days": overdue_days,
                "aging_bucket": bucket or "—",
                "outstanding_amount": round(outstanding, 2),
                "due_date": due_iso or "—",
            }
        else:
            status = "部分回款（余款未到期）" if (received_amount or 0) > 0 or receipts else "未到期"
        detail = (
            f"发票金额 {_money(invoice_amount, currency)}，"
            f"已回款 {_money(received_amount, currency)}，"
            f"未收 {_money(outstanding, currency)}"
        )
        if due_iso:
            detail += f"，到期日 {due_iso}"
        if bucket:
            detail += f"，账龄「{bucket}」"
        if delayed:
            detail += f"，逾期 {overdue_days} 天"
        receipt_stage = _stage(
            key="receipt",
            label="回款",
            status=status,
            date_iso=last_receipt_iso or _id_to_iso(ar.get("snapshot_date_id")),
            planned_date=due_iso,
            delayed=bool(delayed),
            delay_days=overdue_days if delayed else 0,
            attribution=attribution,
            detail=detail,
            facts={
                "invoice_amount": invoice_amount,
                "received_amount": received_amount,
                "outstanding_amount": outstanding,
                "aging_bucket": bucket,
                "overdue_days": overdue_days,
                "due_date": due_iso,
                "snapshot_date": _id_to_iso(ar.get("snapshot_date_id")),
                "receipt_count": len(receipts),
                "receipt_total": receipt_total,
                "last_receipt_date": last_receipt_iso,
            },
        )
    elif receipts:
        receipt_stage = _stage(
            key="receipt",
            label="回款",
            status="已回款（无应收挂账）",
            date_iso=last_receipt_iso,
            planned_date=None,
            delayed=False,
            delay_days=0,
            attribution={},
            detail=(
                f"共 {len(receipts)} 笔回款，合计 {_money(receipt_total, currency)}；"
                "应收快照中无未结清记录"
            ),
            facts={
                "receipt_count": len(receipts),
                "receipt_total": receipt_total,
                "last_receipt_date": last_receipt_iso,
                "aging_bucket": None,
                "outstanding_amount": 0.0,
            },
        )
    else:
        receipt_stage = _stage(
            key="receipt",
            label="回款",
            status="无回款数据",
            date_iso=None,
            planned_date=None,
            delayed=False,
            delay_days=0,
            attribution={},
            detail="收款 / 应收表只覆盖 2026 上半年，该合同暂无回款记录",
            facts={
                "receipt_count": 0,
                "receipt_total": 0.0,
                "last_receipt_date": None,
                "aging_bucket": None,
                "outstanding_amount": None,
            },
        )

    stages = [order_stage, production_stage, shipping_stage, receipt_stage]
    delayed_stages = [s for s in stages if s["delayed"]]
    if not delayed_stages:
        summary = "全链路未发现延期节点"
    else:
        bits = []
        for s in delayed_stages:
            a = s["attribution"]
            days = a.get("delay_days", s.get("delay_days", 0))
            if s["key"] == "shipping":
                bit = f"发货延期 {days} 天"
                if a.get("delay_reason"):
                    bit += f"（{a['delay_reason']}）"
            elif s["key"] == "production":
                bit = f"生产延期 {days} 天"
                extra = []
                if a.get("delay_reason"):
                    extra.append(str(a["delay_reason"]))
                if a.get("kitting_rate_pct") is not None:
                    extra.append(f"齐套率 {a['kitting_rate_pct']}%")
                if a.get("shortage_qty"):
                    extra.append(f"缺料 {int(a['shortage_qty'])} 件")
                if extra:
                    bit += "（" + "，".join(extra) + "）"
            elif s["key"] == "receipt":
                bit = f"回款逾期 {days} 天"
                extra = []
                if a.get("aging_bucket"):
                    extra.append(str(a["aging_bucket"]))
                if a.get("outstanding_amount") is not None:
                    extra.append(f"未收 {_money(a['outstanding_amount'], currency)}")
                if extra:
                    bit += "（" + "，".join(extra) + "）"
            else:
                bit = f"{s['label']}延期 {days} 天"
            bits.append(bit)
        summary = "；".join(bits)

    return {
        "order_id": order_id,
        "order": {
            "order_id": order_id,
            "customer_id": order.get("customer_id"),
            "customer_name": order.get("customer_name"),
            "employee_id": order.get("employee_id"),
            "employee_name": order.get("employee_name"),
            "department": order.get("department"),
            "currency": currency,
            "amount": total_amount,
            "contract_type": order.get("contract_type"),
            "order_status": order.get("order_status"),
            "order_date": order_date_iso,
            "ship_date": ship_plan_iso,
            "actual_ship_date": ship_actual_iso,
        },
        "stages": stages,
        "has_delay": bool(delayed_stages),
        "delayed_nodes": [s["label"] for s in delayed_stages],
        "summary": summary,
    }


def tracking_permission(
    user: User, order: dict, my_department: str | None
) -> tuple[bool, str]:
    if not user.is_restricted:
        return True, ""
    if not user.employee_id:
        return False, "当前账号没有绑定员工编号，无法确定数据范围，请联系管理员"
    if user.role == ROLE_SALESMAN:
        if order.get("employee_id") == user.employee_id:
            return True, ""
        return False, (
            f"当前角色只能查看自己名下的合同，{order.get('order_id')} 不属于你"
        )
    if user.scope_by_department:
        allowed = {d for d in (my_department, *user.scope_departments) if d}
        if order.get("department") in allowed:
            return True, ""
        return False, (
            "当前角色只能查看归属部门（"
            + ("、".join(sorted(allowed)) or "未知")
            + "）业务员的合同"
        )
    return False, "当前角色无权查看该合同"


class OrderTrackingService:

    def __init__(self, repository):
        self.repo = repository

    async def get_timeline(self, order_id: str, user: User, today: date | None = None) -> dict:
        order = await self.repo.get_order(order_id)
        if order is None:
            raise TrackingNotFound(f"合同 {order_id} 不存在")
        my_department = (
            await self.repo.get_employee_department(user.employee_id)
            if user.employee_id else None
        )
        allowed, reason = tracking_permission(user, order, my_department)
        if not allowed:
            raise TrackingForbidden(reason)
        items = await self.repo.get_items(order_id)
        production = await self.repo.get_production(order_id)
        materials = await self.repo.get_materials(order_id)
        receipts = await self.repo.get_receipts(order_id)
        receivable = await self.repo.get_receivable(order_id)
        return build_timeline(
            order=order,
            items=items,
            production=production,
            materials=materials,
            receipts=receipts,
            receivable=receivable,
            today=today,
        )

    async def get_examples(self, user: User) -> list[dict]:
        employee_id = None
        departments = None
        if user.is_restricted:
            if not user.employee_id:
                return []
            if user.role == ROLE_SALESMAN:
                employee_id = user.employee_id
            elif user.scope_by_department:
                my_department = await self.repo.get_employee_department(user.employee_id)
                departments = sorted({
                    d for d in (my_department, *user.scope_departments) if d
                })
                if not departments:
                    return []
            else:
                return []

        rows = await self.repo.find_examples(employee_id, departments)
        examples: list[dict] = []
        seen: set[str] = set()

        def add(order_id, label: str, hint: str = ""):
            if not order_id or order_id in seen:
                return
            seen.add(order_id)
            examples.append({"order_id": order_id, "label": label, "hint": hint})

        row = rows.get("production_shortage")
        if row:
            add(
                row.get("order_id"),
                f"生产延期 {int(row.get('prod_delay') or 0)} 天 + 缺料 {int(row.get('shortage') or 0)} 件",
                "含齐套率 / 缺料归因",
            )
        row = rows.get("overdue_receivable")
        if row:
            add(
                row.get("order_id"),
                f"应收逾期 {int(row.get('overdue_days') or 0)} 天（{row.get('aging_bucket') or '逾期'}）",
                "逾期回款标红",
            )
        row = rows.get("open_receivable")
        if row:
            add(
                row.get("order_id"),
                f"余款未到期（未收 {float(row.get('outstanding_amount') or 0):,.2f} {row.get('currency') or ''}）",
                "展示未到期应收",
            )
        row = rows.get("paid")
        if row:
            add(row.get("order_id"), "已发货并回款结清（无应收挂账）", "全链路无逾期")
        return examples
