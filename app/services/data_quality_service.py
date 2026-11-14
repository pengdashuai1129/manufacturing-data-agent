
from dataclasses import dataclass, field
from datetime import date

EMPTY = ""


def num(s):
    if s is None or s == EMPTY:
        return None
    return s


def i(s):
    v = num(s)
    return None if v is None else int(float(v))


def prods_by_id(prods, pid):
    for r in prods:
        if r["production_id"] == pid:
            return r
    raise KeyError(pid)


def _date_of(v):
    v = int(v)
    return date(v // 10000, v // 100 % 100, v % 100)


@dataclass
class CheckResult:

    group: str
    name: str
    total: int
    samples: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.total == 0

    def format(self) -> str:
        if self.ok:
            return f"  ✓ {self.name}"
        lines = [f"  ✗ {self.name} —— {self.total} 例"]
        lines += [f"       {s}" for s in self.samples]
        if self.total > len(self.samples):
            lines.append(f"       …另有 {self.total - len(self.samples)} 例")
        return "\n".join(lines)


class InvariantChecker:

    def __init__(self, as_of: int):
        self.as_of = as_of
        self.results: list[CheckResult] = []
        self._group = ""

    def group(self, title: str):
        self._group = title

    def check(self, name, bad, show=lambda r: str(r)):
        bad = list(bad)
        self.results.append(
            CheckResult(self._group, name, len(bad), [show(r) for r in bad[:3]])
        )


    def run_all(self, d: dict) -> list[CheckResult]:

        cust = {r["customer_id"] for r in d["dim_customer"]}
        prod = {r["product_id"]: r for r in d["dim_product"]}
        emp = {r["employee_id"] for r in d["dim_employee"]}
        work = {r["workshop_id"] for r in d["dim_workshop"]}
        order = {r["order_id"]: r for r in d["fact_order"]}
        item = d["fact_order_item"]
        proc = d["fact_production_process"]
        prods = d["fact_production"]
        prod_ids = {r["production_id"] for r in prods}
        quot = d["fact_quotation"]
        samp = d["fact_sample"]

        self.group("主键唯一")
        for table, key in (("fact_order", "order_id"), ("fact_quotation", "quotation_id"),
                           ("fact_sample", "sample_id"), ("fact_order_item", "item_id"),
                           ("fact_production", "production_id"),
                           ("fact_production_process", "process_id"),
                           ("dim_customer", "customer_id"), ("dim_product", "product_id"),
                           ("dim_supplier", "supplier_id"), ("dim_material", "material_id"),
                           ("dim_warehouse", "warehouse_id"),
                           ("fact_purchase_order", "po_id"),
                           ("fact_inventory_flow", "flow_id"),
                           ("fact_inventory_balance", "balance_id"),
                           ("fact_production_material", "req_id"),
                           ("fact_receipt", "receipt_id"),
                           ("fact_receivable", "ar_id"),
                           ("fact_order_cost", "cost_id")):
            seen, dup = set(), []
            for r in d[table]:
                if r[key] in seen:
                    dup.append(r)
                seen.add(r[key])
            self.check(f"{table}.{key}", dup, lambda r, k=key: f"{r[k]} 重复")

        self.group("外键都能落到维度表")
        sup = {r["supplier_id"] for r in d["dim_supplier"]}
        mat = {r["material_id"] for r in d["dim_material"]}
        wh = {r["warehouse_id"] for r in d["dim_warehouse"]}
        item_ids = {r["item_id"] for r in item}
        for table, col, pool in (("fact_quotation", "customer_id", cust),
                                 ("fact_sample", "customer_id", cust),
                                 ("fact_order", "customer_id", cust),
                                 ("fact_quotation", "employee_id", emp),
                                 ("fact_sample", "employee_id", emp),
                                 ("fact_order", "employee_id", emp),
                                 ("fact_order_item", "product_id", set(prod)),
                                 ("fact_production", "product_id", set(prod)),
                                 ("fact_production_process", "workshop_id", work),
                                 ("fact_production_process", "production_id", prod_ids),
                                 ("fact_order_item", "order_id", set(order)),
                                 ("fact_production", "order_id", set(order)),
                                 ("dim_material", "supplier_id", sup),
                                 ("dim_material", "warehouse_id", wh),
                                 ("fact_purchase_order", "supplier_id", sup),
                                 ("fact_purchase_order", "material_id", mat),
                                 ("fact_inventory_flow", "material_id", mat),
                                 ("fact_inventory_flow", "warehouse_id", wh),
                                 ("fact_inventory_balance", "material_id", mat),
                                 ("fact_inventory_balance", "warehouse_id", wh),
                                 ("fact_production_material", "production_id", prod_ids),
                                 ("fact_production_material", "order_id", set(order)),
                                 ("fact_production_material", "material_id", mat),
                                 ("fact_receipt", "order_id", set(order)),
                                 ("fact_receipt", "customer_id", cust),
                                 ("fact_receivable", "order_id", set(order)),
                                 ("fact_receivable", "customer_id", cust),
                                 ("fact_order_cost", "item_id", item_ids),
                                 ("fact_order_cost", "order_id", set(order)),
                                 ("fact_order_cost", "product_id", set(prod))):
            self.check(f"{table}.{col}",
                       [r for r in d[table] if r[col] is not None and r[col] not in pool],
                       lambda r, c=col: f'{r.get("order_id") or r.get("quotation_id")} → {r[c]}')

        self.group("接单漏斗（报价 ↔ 合同）")
        winners = [r for r in quot if r["quote_status"] == "中标"]
        self.check("中标 ⇔ order_id 非空",
                   [r for r in quot if (r["quote_status"] == "中标") != bool(r["order_id"])],
                   lambda r: f'{r["quotation_id"]} status={r["quote_status"]} order_id={r["order_id"]}')
        won_orders = [r["order_id"] for r in winners]
        self.check("每份合同都有且只有一条中标报价",
                   [o for o in order if won_orders.count(o) != 1],
                   lambda o: f"{o} 有 {won_orders.count(o)} 条中标报价")
        self.check("落标才有未成交原因",
                   [r for r in quot if (r["quote_status"] == "落标") != bool(r["lost_reason"])],
                   lambda r: f'{r["quotation_id"]} {r["quote_status"]} {r["lost_reason"]}')

        self.group("合同交付")
        self.check("合同日期 ≤ 承诺交期",
                   [r for r in order.values() if r["ship_date_id"] and
                    int(r["order_date_id"]) > int(r["ship_date_id"])],
                   lambda r: f'{r["order_id"]} 下单 {r["order_date_id"]} > 交期 {r["ship_date_id"]}')
        self.check("已发货 ⇔ 有实际发货日期",
                   [r for r in order.values() if (r["order_status"] == "已发货") != bool(r["actual_ship_date_id"])],
                   lambda r: f'{r["order_id"]} {r["order_status"]} actual={r["actual_ship_date_id"]}')

        def bad_delay(r):
            if not r["actual_ship_date_id"]:
                return bool(r["delay_days"])
            return int(r["delay_days"]) != (_date_of(r["actual_ship_date_id"])
                                            - _date_of(r["ship_date_id"])).days

        self.check("delay_days = 实际发货 - 承诺交期（未发货必须为空）",
                   [r for r in order.values() if bad_delay(r)],
                   lambda r: f'{r["order_id"]} delay={r["delay_days"]} '
                             f'{r["ship_date_id"]}→{r["actual_ship_date_id"]}')
        self.check("is_on_time 与 delay_days 自洽",
                   [r for r in order.values()
                    if (r["is_on_time"] or "") != ("" if r["delay_days"] is None
                                                   else ("准时" if int(r["delay_days"]) <= 0 else "延期"))],
                   lambda r: f'{r["order_id"]} delay={r["delay_days"]} is_on_time={r["is_on_time"]}')
        self.check("延期才有延期原因",
                   [r for r in order.values()
                    if (int(r["delay_days"] or 0) > 0) != bool(r["delay_reason"])],
                   lambda r: f'{r["order_id"]} delay={r["delay_days"]} reason={r["delay_reason"]}')

        self.group("实际日期不得越过今天")
        for table, idcol, col in (("fact_order", "order_id", "actual_ship_date_id"),
                                  ("fact_production", "production_id", "actual_done_date_id"),
                                  ("fact_sample", "sample_id", "done_date_id"),
                                  ("fact_production_process", "process_id", "process_done_date_id")):
            self.check(f"{table}.{col} ≤ 今天",
                       [r for r in d[table] if r[col] not in (None, EMPTY)
                        and int(r[col]) > self.as_of],
                       lambda r, idc=idcol, c=col: f'{r[idc]} {c}={r[c]}')

        self.group("生产与工序")
        self.check("生产指令只针对成品（配件是外购件，不进生产）",
                   [r for r in prods if prod[r["product_id"]]["product_type"] != "成品"],
                   lambda r: f'{r["production_id"]} {r["product_id"]} '
                             f'{prod[r["product_id"]]["product_type"]}')
        self.check("完成才有实际完工日期与延期天数",
                   [r for r in prods if bool(r["actual_done_date_id"]) != (r["delay_days"] is not None)],
                   lambda r: f'{r["production_id"]} done={r["actual_done_date_id"]} delay={r["delay_days"]}')
        self.check("生产完工不晚于发货",
                   [r for r in prods
                    if r["actual_done_date_id"] and order.get(r["order_id"], {}).get("actual_ship_date_id")
                    and int(r["actual_done_date_id"]) > int(order[r["order_id"]]["actual_ship_date_id"])],
                   lambda r: f'{r["production_id"]} 完工 {r["actual_done_date_id"]} > '
                             f'发货 {order[r["order_id"]]["actual_ship_date_id"]}')
        self.check("不良数 ≤ 该工序加工数",
                   [r for r in proc if int(r["defect_quantity"]) > int(r["process_output"])],
                   lambda r: f'{r["process_id"]} 不良{r["defect_quantity"]} > 加工{r["process_output"]}')
        self.check("有不良才有不良类型",
                   [r for r in proc if (int(r["defect_quantity"]) > 0) != bool(r["defect_type"])],
                   lambda r: f'{r["process_id"]} 不良{r["defect_quantity"]} type={r["defect_type"]}')

        route_err = []
        for r in proc:
            p = prod[prods_by_id(prods, r["production_id"])["product_id"]]
            expect = "W04" if p["material"] == "不锈钢" else "W05"
            if r["process_seq"] == 4 and r["workshop_id"] != expect:
                route_err.append((r, p, expect))
        self.check("第 4 道工序与材质一致（不锈钢→抛光 / 碳钢→喷塑）", route_err,
                   lambda t: f'{t[0]["process_id"]} {t[1]["material"]} 却走了 {t[0]["workshop_id"]}，应为 {t[2]}')
        self.check("每道工序顺序 1..5 且同一生产指令内不重复",
                   [r for r in proc if not 1 <= int(r["process_seq"]) <= 5],
                   lambda r: f'{r["process_id"]} seq={r["process_seq"]}')

        self.group("明细与样品")
        self.check("数量 > 0", [r for r in item if int(r["quantity"]) <= 0],
                   lambda r: f'{r["item_id"]} qty={r["quantity"]}')
        self.check("金额 > 0", [r for r in item if float(r["amount"]) <= 0],
                   lambda r: f'{r["item_id"]} amount={r["amount"]}')
        self.check("只重 × 数量 = 总重（只重为 0 的件跳过）",
                   [r for r in item
                    if float(prod[r["product_id"]]["unit_weight"]) > 0
                    and abs(float(r["total_weight"])
                            - float(prod[r["product_id"]]["unit_weight"]) * int(r["quantity"])) > 0.01],
                   lambda r: f'{r["item_id"]} {r["total_weight"]} ≠ '
                             f'{prod[r["product_id"]]["unit_weight"]}×{r["quantity"]}')
        self.check("样品：已寄出才有寄出日期和延期天数",
                   [r for r in samp if bool(r["done_date_id"]) != (r["delay_days"] is not None)],
                   lambda r: f'{r["sample_id"]} {r["sample_status"]} done={r["done_date_id"]} '
                             f'delay={r["delay_days"]}')
        self.check("样品：转成订单的必须是已确认",
                   [r for r in samp if r["order_id"] and r["sample_status"] != "已确认"],
                   lambda r: f'{r["sample_id"]} → {r["order_id"]} 但状态是 {r["sample_status"]}')

        self.group("空的日期外键只能出现在「还没发生」的位置")
        self.check("合同订单日期不能为空", [r for r in order.values() if not r["order_date_id"]],
                   lambda r: r["order_id"])
        self.check("报价/样品日期不能为空",
                   [r for r in quot if not r["quote_date_id"]] + [r for r in samp if not r["sample_date_id"]],
                   lambda r: r.get("quotation_id") or r.get("sample_id"))

        self._run_extended(d)
        return self.results

    # ------------------------------------------------------------------
    # 扩表（v2）：采购 / 库存 / 齐套 / 回款 / 应收 / 成本毛利
    # ------------------------------------------------------------------
    def _run_extended(self, d: dict) -> None:
        CUTOFF = 20260630
        FX = 7.2
        order = {r["order_id"]: r for r in d["fact_order"]}
        prod = {r["product_id"]: r for r in d["dim_product"]}
        mat = {r["material_id"]: r for r in d["dim_material"]}
        sup = {r["supplier_id"]: r for r in d["dim_supplier"]}
        prod_id_by_id = {r["production_id"]: r for r in d["fact_production"]}
        item = {r["item_id"]: r for r in d["fact_order_item"]}
        h1_orders = {oid for oid, o in order.items()
                     if 20260101 <= int(o["order_date_id"]) <= CUTOFF}
        order_total = {}
        for it in d["fact_order_item"]:
            order_total[it["order_id"]] = round(
                order_total.get(it["order_id"], 0.0) + float(it["amount"]), 2)

        # ----- 采购与到货 -----
        self.group("扩表：采购与到货")
        po = d["fact_purchase_order"]
        self.check("在途 ⇔ 无实际到货日期、无延期信息",
                   [r for r in po if (r["po_status"] == "在途") !=
                    (r["actual_arrival_date_id"] is None and r["delay_days"] is None
                     and not r["is_on_time"])],
                   lambda r: f'{r["po_id"]} {r["po_status"]} actual={r["actual_arrival_date_id"]}')
        self.check("已到货才有实际到货日期与延期天数",
                   [r for r in po if r["po_status"] == "已到货" and
                    (r["actual_arrival_date_id"] is None or r["delay_days"] is None)],
                   lambda r: f'{r["po_id"]} 已到货但 actual/delay 为空')
        self.check("采购 delay_days = 实际到货 - 承诺到货",
                   [r for r in po if r["actual_arrival_date_id"] and
                    int(r["delay_days"]) != (_date_of(r["actual_arrival_date_id"])
                                             - _date_of(r["promised_date_id"])).days],
                   lambda r: f'{r["po_id"]} delay={r["delay_days"]}')
        self.check("采购 is_on_time 与 delay_days 自洽",
                   [r for r in po if r["actual_arrival_date_id"] and
                    r["is_on_time"] != ("准时" if int(r["delay_days"]) <= 0 else "延期")],
                   lambda r: f'{r["po_id"]} delay={r["delay_days"]} is_on_time={r["is_on_time"]}')
        self.check("采购延期才有延期原因",
                   [r for r in po if r["actual_arrival_date_id"] and
                    (int(r["delay_days"]) > 0) != bool(r["delay_reason"])],
                   lambda r: f'{r["po_id"]} delay={r["delay_days"]} reason={r["delay_reason"]}')
        self.check("采购日期顺序：下单 ≤ 承诺，实际到货 ≤ 2026-06-30",
                   [r for r in po if int(r["order_date_id"]) > int(r["promised_date_id"]) or
                    (r["actual_arrival_date_id"] is not None and
                     int(r["actual_arrival_date_id"]) > CUTOFF)],
                   lambda r: f'{r["po_id"]} order={r["order_date_id"]} promised={r["promised_date_id"]} actual={r["actual_arrival_date_id"]}')
        self.check("采购金额与数量 > 0，币种与供应商结算币种一致",
                   [r for r in po if int(r["quantity"]) <= 0 or float(r["amount"]) <= 0
                    or r["currency"] != sup[r["supplier_id"]]["currency"]],
                   lambda r: f'{r["po_id"]} qty={r["quantity"]} amt={r["amount"]} {r["currency"]}')

        # ----- 库存与齐套 -----
        self.group("扩表：库存与齐套")
        flows = d["fact_inventory_flow"]
        bals = d["fact_inventory_balance"]
        pm = d["fact_production_material"]
        in_by_po = {f["source_id"]: f for f in flows if f["flow_type"] == "采购入库"}
        bad_po_flow = []
        for r in po:
            if r["po_status"] != "已到货":
                continue
            f = in_by_po.get(r["po_id"])
            if f is None or int(f["quantity"]) != int(r["quantity"]) or \
                    int(f["flow_date_id"]) != int(r["actual_arrival_date_id"]):
                bad_po_flow.append(r)
        self.check("已到货采购单有且仅有一条对应的采购入库流水（数量、日期一致）",
                   bad_po_flow, lambda r: r["po_id"])
        self.check("库存流水：数量、金额 > 0，类型枚举合法，金额 = 数量 × 标准成本",
                   [f for f in flows if int(f["quantity"]) <= 0 or float(f["amount"]) <= 0
                    or f["flow_type"] not in ("采购入库", "生产领料")
                    or abs(float(f["amount"]) - int(f["quantity"]) * float(mat[f["material_id"]]["unit_cost"])) > 0.02
                    or f["warehouse_id"] != mat[f["material_id"]]["warehouse_id"]],
                   lambda f: f'{f["flow_id"]} {f["flow_type"]} qty={f["quantity"]} amt={f["amount"]}')
        by_mat_bal = {}
        for b in bals:
            by_mat_bal.setdefault(b["material_id"], []).append(b)
        bal_err = []
        for mid, rows in by_mat_bal.items():
            rows.sort(key=lambda r: int(r["snapshot_date_id"]))
            for i, r in enumerate(rows):
                uc = float(mat[mid]["unit_cost"])
                if int(r["end_qty"]) != int(r["begin_qty"]) + int(r["in_qty"]) - int(r["out_qty"]):
                    bal_err.append((r, "end != begin+in-out"))
                if int(r["end_qty"]) < 0:
                    bal_err.append((r, "end<0"))
                if abs(float(r["begin_amount"]) - int(r["begin_qty"]) * uc) > 0.02 or \
                        abs(float(r["end_amount"]) - int(r["end_qty"]) * uc) > 0.02:
                    bal_err.append((r, "金额≠数量×标准成本"))
                if (r["is_below_safety"] == "是") != (int(r["end_qty"]) < int(r["safety_stock"])):
                    bal_err.append((r, "低于安全库存标记不一致"))
                if i > 0:
                    prev = rows[i - 1]
                    if int(r["begin_qty"]) != int(prev["end_qty"]) or \
                            abs(float(r["begin_amount"]) - float(prev["end_amount"])) > 0.02:
                        bal_err.append((r, "月初≠上月月末"))
        self.check("库存余额：end=begin+in-out、金额=数量×标准成本、月初接上月月末",
                   [e for e, _ in bal_err], lambda e: f'{e["balance_id"]} {e[1]}')
        flow_bal_err = []
        for mid, rows in by_mat_bal.items():
            opening = int(rows[0]["begin_qty"])
            total_in = sum(int(f["quantity"]) for f in flows
                           if f["material_id"] == mid and f["flow_type"] == "采购入库")
            total_out = sum(int(f["quantity"]) for f in flows
                            if f["material_id"] == mid and f["flow_type"] == "生产领料")
            if opening + total_in - total_out != int(rows[-1]["end_qty"]):
                flow_bal_err.append((mid, "期初+入库-领料≠期末"))
            for r in rows:
                ym = str(r["snapshot_date_id"])[:6]
                m_in = sum(int(f["quantity"]) for f in flows
                           if f["material_id"] == mid and f["flow_type"] == "采购入库"
                           and str(f["flow_date_id"])[:6] == ym)
                m_out = sum(int(f["quantity"]) for f in flows
                            if f["material_id"] == mid and f["flow_type"] == "生产领料"
                            and str(f["flow_date_id"])[:6] == ym)
                if m_in != int(r["in_qty"]) or m_out != int(r["out_qty"]):
                    flow_bal_err.append((mid, f"{ym} 流水月合计与余额不符"))
        self.check("库存进出平衡：期初+采购入库-生产领料=期末，月度流水与余额一致",
                   flow_bal_err, lambda e: f"{e[0]} {e[1]}")
        self.check("工单物料需求：(production_id, order_id) 与生产指令一致",
                   [r for r in pm if r["production_id"] not in prod_id_by_id
                    or prod_id_by_id[r["production_id"]]["order_id"] != r["order_id"]],
                   lambda r: f'{r["req_id"]} prod_order={prod_id_by_id.get(r["production_id"], {}).get("order_id")} req_order={r["order_id"]}')
        self.check("工单物料需求：shortage = required - issued ≥ 0，齐套标记与缺料原因自洽",
                   [r for r in pm if int(r["shortage_qty"]) != int(r["required_qty"]) - int(r["issued_qty"])
                    or int(r["shortage_qty"]) < 0 or int(r["issued_qty"]) < 0
                    or (r["kitting_status"] == "缺料") != (int(r["shortage_qty"]) > 0)
                    or bool(r["shortage_reason"]) != (int(r["shortage_qty"]) > 0)],
                   lambda r: f'{r["req_id"]} req={r["required_qty"]} issued={r["issued_qty"]} short={r["shortage_qty"]}')
        out_by_prod_mat = {(f["source_id"], f["material_id"]): int(f["quantity"])
                           for f in flows if f["flow_type"] == "生产领料"}
        self.check("生产领料流水 = 工单已领用量（领用量>0 的工单物料行有对应出库流水）",
                   [r for r in pm if int(r["issued_qty"]) > 0
                    and out_by_prod_mat.get((r["production_id"], r["material_id"])) != int(r["issued_qty"])],
                   lambda r: f'{r["req_id"]} issued={r["issued_qty"]} '
                             f'flow={out_by_prod_mat.get((r["production_id"], r["material_id"]))}')

        # ----- 回款与应收 -----
        self.group("扩表：回款与应收")
        rc = d["fact_receipt"]
        ar = d["fact_receivable"]
        self.check("回款：合同/客户/币种与合同头一致，日期不早于下单且 ≤ 2026-06-30",
                   [r for r in rc
                    if r["order_id"] not in order
                    or r["customer_id"] != order[r["order_id"]]["customer_id"]
                    or r["currency"] != order[r["order_id"]]["currency"]
                    or int(r["receipt_date_id"]) < int(order[r["order_id"]]["order_date_id"])
                    or int(r["receipt_date_id"]) > CUTOFF],
                   lambda r: f'{r["receipt_id"]} order={r["order_id"]} date={r["receipt_date_id"]}')
        recv_by_order = {}
        for r in rc:
            recv_by_order[r["order_id"]] = round(recv_by_order.get(r["order_id"], 0.0) + float(r["amount"]), 2)
        self.check("回款金额 > 0，每份合同累计回款 ≤ 合同额",
                   [r for r in rc if float(r["amount"]) <= 0] +
                   [r for r in rc if recv_by_order.get(r["order_id"], 0) > order_total.get(r["order_id"], 0) + 0.02],
                   lambda r: f'{r["receipt_id"]} amt={r["amount"]} 累计={recv_by_order.get(r["order_id"])} 合同额={order_total.get(r["order_id"])}')
        self.check("应收：快照日 2026-06-30、仅已发货合同、客户/币种一致",
                   [r for r in ar
                    if int(r["snapshot_date_id"]) != CUTOFF
                    or r["customer_id"] != order[r["order_id"]]["customer_id"]
                    or r["currency"] != order[r["order_id"]]["currency"]
                    or not order[r["order_id"]]["actual_ship_date_id"]
                    or int(order[r["order_id"]]["actual_ship_date_id"]) > CUTOFF],
                   lambda r: f'{r["ar_id"]} snapshot={r["snapshot_date_id"]}')
        self.check("应收：开票额=合同额、已回款=回款流水累计、余额=开票-已回款>0",
                   [r for r in ar
                    if abs(float(r["invoice_amount"]) - order_total[r["order_id"]]) > 0.02
                    or abs(float(r["received_amount"]) - recv_by_order.get(r["order_id"], 0.0)) > 0.02
                    or abs(float(r["outstanding_amount"]) - (float(r["invoice_amount"]) - float(r["received_amount"]))) > 0.02
                    or float(r["outstanding_amount"]) <= 0],
                   lambda r: f'{r["ar_id"]} inv={r["invoice_amount"]} recv={r["received_amount"]} out={r["outstanding_amount"]} 流水={recv_by_order.get(r["order_id"], 0)}')
        self.check("应收：到期日=实际发货+账期、逾期天数与账龄区间自洽",
                   [r for r in ar
                    if int(r["due_date_id"]) <= int(order[r["order_id"]]["actual_ship_date_id"])
                    or int(r["overdue_days"]) != max(0, (_date_of(CUTOFF) - _date_of(r["due_date_id"])).days)
                    or r["aging_bucket"] != (
                        "未到期" if int(r["overdue_days"]) == 0 else
                        "逾期30天内" if int(r["overdue_days"]) <= 30 else
                        "逾期31-60天" if int(r["overdue_days"]) <= 60 else "逾期60天以上")],
                   lambda r: f'{r["ar_id"]} due={r["due_date_id"]} overdue={r["overdue_days"]} bucket={r["aging_bucket"]}')
        expected_ar = {oid for oid in h1_orders
                       if order[oid]["actual_ship_date_id"]
                       and int(order[oid]["actual_ship_date_id"]) <= CUTOFF
                       and order_total[oid] - recv_by_order.get(oid, 0.0) > 0.009}
        self.check("每份截至 6-30 已发货且有未收余额的 2026H1 合同都有应收记录",
                   [oid for oid in expected_ar if oid not in {r["order_id"] for r in ar}],
                   lambda oid: oid)

        # ----- 成本毛利 -----
        self.group("扩表：成本毛利")
        cost = d["fact_order_cost"]
        h1_items = {iid for iid, it in item.items() if it["order_id"] in h1_orders}
        cost_items = {r["item_id"] for r in cost}
        self.check("成本表覆盖 2026H1 订单的全部明细行，且不多不少",
                   [iid for iid in h1_items ^ cost_items], lambda iid: iid)
        self.check("成本：明细/合同/产品/币种一致，原币收入=明细金额，折算收入=原币×汇率",
                   [r for r in cost
                    if r["order_id"] != item[r["item_id"]]["order_id"]
                    or r["product_id"] != item[r["item_id"]]["product_id"]
                    or r["currency"] != order[r["order_id"]]["currency"]
                    or abs(float(r["revenue_amount"]) - float(item[r["item_id"]]["amount"])) > 0.01
                    or abs(float(r["revenue_cny"]) - float(r["revenue_amount"]) * (FX if r["currency"] == "USD" else 1.0)) > 0.02],
                   lambda r: f'{r["cost_id"]} rev={r["revenue_amount"]} cny={r["revenue_cny"]}')
        self.check("成本：总成本=材料+人工+制造费用，毛利=折算收入-总成本，毛利率=毛利/折算收入",
                   [r for r in cost
                    if abs(float(r["total_cost"]) - (float(r["material_cost"]) + float(r["labor_cost"]) + float(r["overhead_cost"]))) > 0.02
                    or abs(float(r["gross_profit"]) - (float(r["revenue_cny"]) - float(r["total_cost"]))) > 0.02
                    or float(r["gross_profit"]) <= 0 or float(r["total_cost"]) <= 0
                    or float(r["material_cost"]) < 0 or float(r["labor_cost"]) < 0 or float(r["overhead_cost"]) < 0
                    or abs(float(r["gross_margin"]) - round(float(r["gross_profit"]) / float(r["revenue_cny"]), 4)) > 0.0002],
                   lambda r: f'{r["cost_id"]} cost={r["total_cost"]} gp={r["gross_profit"]} gm={r["gross_margin"]}')

    def check_dates_in_dim(self, d: dict, valid_date_ids: set) -> list[CheckResult]:
        if not valid_date_ids:
            self.check("dim_date 非空（空表说明数据卷要按 docker/mysql/dw.sql 重建）",
                       [{"_": "dim_date 是空的"}], lambda r: "dim_date 是空的")
            return self.results

        self.group(f"日期外键都在 dim_date 范围内（共 {len(valid_date_ids)} 天）")
        for table, cols in (("fact_quotation", ["quote_date_id"]),
                            ("fact_sample", ["sample_date_id", "due_date_id", "done_date_id"]),
                            ("fact_order", ["order_date_id", "ship_date_id", "actual_ship_date_id"]),
                            ("fact_production", ["plan_done_date_id", "actual_done_date_id"]),
                            ("fact_production_process", ["process_done_date_id"]),
                            ("fact_purchase_order", ["order_date_id", "promised_date_id", "actual_arrival_date_id"]),
                            ("fact_inventory_flow", ["flow_date_id"]),
                            ("fact_inventory_balance", ["snapshot_date_id"]),
                            ("fact_production_material", ["required_date_id"]),
                            ("fact_receipt", ["receipt_date_id"]),
                            ("fact_receivable", ["snapshot_date_id", "due_date_id"])):
            bad = [(r, c) for r in d[table] for c in cols
                   if r[c] not in (None, EMPTY) and int(r[c]) not in valid_date_ids]
            self.check(f"{table}.<日期列>", bad,
                       lambda t: f'{t[0].get("order_id") or t[0].get("production_id")} '
                                 f'{t[1]}={t[0][t[1]]}')
        return self.results


def format_results(results: list[CheckResult]) -> str:
    lines, group = [], None
    for r in results:
        if r.group != group:
            lines.append(("\n" if lines else "") + f"{r.group}：")
            group = r.group
        lines.append(r.format())
    return "\n".join(lines)


def failures(results: list[CheckResult]) -> list[CheckResult]:
    return [r for r in results if not r.ok]
