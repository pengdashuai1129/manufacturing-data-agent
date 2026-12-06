"""扩表（v2）种子数据生成：在销售/生产基础表基础上，生成 2026 年上半年的
采购 / 库存 / 齐套 / 回款 / 应收 / 成本毛利 10 张表 CSV。

结构与流程按制造业常见做法设计，数据为模拟生成，固定随机种子可重复。
输入：data/ 下原有 10 个事实/维度 CSV（step1 产物）
输出：data/ 下新增 10 个 CSV，以及目录末尾打印的关键汇总校验。

用法：
    uv run python -m app.scripts.step3_generate_extended_csv
"""
import calendar
import csv
import hashlib
import io
import random
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

DATA_DIR = Path(__file__).parents[2] / "data"

SEED = 20261223
FX = 7.2
HALF_START = date(2026, 1, 1)
CUTOFF = date(2026, 6, 30)
SNAP = 20260630


def d2id(d: date) -> int:
    return int(d.strftime("%Y%m%d"))


def id2d(v) -> date:
    v = int(v)
    return date(v // 10000, v // 100 % 100, v % 100)


def read_csv(name):
    with open(DATA_DIR / name, encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh))


def write_csv(name, rows, columns):
    path = DATA_DIR / name
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=columns)
        w.writeheader()
        w.writerows([{k: r.get(k, "") for k in columns} for r in rows])
    print(f"  写出 {name:<32}{len(rows):>6} 行")


def rng_for(tag: str) -> random.Random:
    h = hashlib.md5(f"{SEED}-{tag}".encode()).hexdigest()
    return random.Random(int(h[:12], 16))


# ---------------------------------------------------------------------------
# 维度定义：供应商 / 物料 / 仓库（名称均为示例）
# ---------------------------------------------------------------------------
SUPPLIERS = [
    # supplier_id, name, category, region, level, term, currency, status
    ("S001", "佛山鑫诚不锈钢制品有限公司", "管材", "广东佛山", "A", 30, "CNY", "合作中"),
    ("S002", "无锡临港管业有限公司", "管材", "江苏无锡", "A", 30, "CNY", "合作中"),
    ("S003", "天津北辰钢材贸易有限公司", "管材", "天津", "B", 30, "CNY", "合作中"),
    ("S004", "宁波镇海电气科技有限公司", "电器件", "浙江宁波", "A", 45, "CNY", "合作中"),
    ("S005", "温州瓯海电子有限公司", "电器件", "浙江温州", "B", 30, "CNY", "合作中"),
    ("S006", "东莞长安五金制品有限公司", "五金件", "广东东莞", "B", 30, "CNY", "合作中"),
    ("S007", "苏州吴江粉末材料有限公司", "表面处理材料", "江苏苏州", "B", 15, "CNY", "合作中"),
    ("S008", "嘉兴南湖包装材料有限公司", "包装材料", "浙江嘉兴", "C", 15, "CNY", "合作中"),
    ("S009", "新加坡启源电子私人有限公司", "电器件", "新加坡", "B", 60, "USD", "合作中"),
    ("S010", "常州新北抛光耗材有限公司", "表面处理材料", "江苏常州", "C", 15, "CNY", "暂停合作"),
]

WAREHOUSES = [
    ("WH01", "原料仓", "原料仓", "佛山一厂区东侧"),
    ("WH02", "五金电器仓", "五金电器仓", "佛山一厂区北侧"),
    ("WH03", "辅料包装仓", "辅料包装仓", "佛山二厂区西侧"),
]

# material_id, name, type, spec, unit, unit_cost, supplier_id, warehouse_id, safety_factor
MATERIALS = [
    ("M001", "304不锈钢圆管", "原材料", "Φ32×1.5", "支", 68.50, "S001", "WH01", 0.35),
    ("M002", "304不锈钢方管", "原材料", "40×20×1.2", "支", 52.00, "S002", "WH01", 0.35),
    ("M003", "304不锈钢椭圆管", "原材料", "50×25×1.2", "支", 46.80, "S001", "WH01", 0.35),
    ("M004", "碳钢圆管", "原材料", "Φ32×1.5", "支", 19.60, "S003", "WH01", 0.35),
    ("M005", "碳钢方管", "原材料", "40×20×1.2", "支", 15.20, "S003", "WH01", 0.35),
    ("M006", "碳钢椭圆管", "原材料", "50×25×1.2", "支", 13.80, "S002", "WH01", 0.35),
    ("M007", "壁挂支承套件", "外购件", "四件套/一个跑风二个丝堵", "套", 12.50, "S006", "WH02", 0.40),
    ("M008", "不锈钢挂件", "外购件", "壁挂 L 型", "件", 6.80, "S006", "WH02", 0.40),
    ("M009", "堵头/跑风组件", "外购件", "水热专用", "套", 3.20, "S006", "WH02", 0.40),
    ("M010", "安装螺丝包", "外购件", "M8×80 膨胀螺丝", "包", 2.10, "S006", "WH02", 0.40),
    ("M011", "焊接法兰接头", "外购件", "内丝 1/2", "件", 4.50, "S006", "WH02", 0.40),
    ("M012", "电加热棒 200W", "外购件", "200W/230V", "件", 38.00, "S005", "WH02", 0.45),
    ("M013", "电加热棒 500W", "外购件", "500W/230V", "件", 46.50, "S005", "WH02", 0.45),
    ("M014", "智能触摸温控器", "外购件", "230V/16A", "件", 62.00, "S004", "WH02", 0.45),
    ("M015", "电热绳", "外购件", "230V/60W", "根", 18.00, "S005", "WH02", 0.45),
    ("M016", "电源线组", "外购件", "1.4m 带插头", "套", 7.50, "S009", "WH02", 0.45),
    ("M017", "枪灰色喷塑粉末", "辅料", "RAL 枪灰", "kg", 28.00, "S007", "WH03", 0.50),
    ("M018", "磨砂黑喷塑粉末", "辅料", "RAL 磨砂黑", "kg", 26.50, "S007", "WH03", 0.50),
    ("M019", "抛光蜡", "辅料", "不锈钢专用", "kg", 22.00, "S010", "WH03", 0.50),
    ("M020", "抛光轮", "辅料", "Φ300 麻轮", "个", 15.00, "S010", "WH03", 0.50),
    ("M021", "拉丝耗材", "辅料", "拉丝轮组", "套", 9.00, "S010", "WH03", 0.50),
    ("M022", "五层瓦楞纸箱", "包装材料", "按品号定制", "个", 8.50, "S008", "WH03", 0.30),
    ("M023", "珍珠棉护角", "包装材料", "通用", "套", 1.20, "S008", "WH03", 0.30),
    ("M024", "缠绕膜", "包装材料", "50cm×300m", "卷", 35.00, "S008", "WH03", 0.30),
    ("M025", "木托盘", "包装材料", "1100×1100", "个", 42.00, "S008", "WH03", 0.30),
    ("M026", "说明书/标签套件", "包装材料", "多语言通用", "套", 0.60, "S008", "WH03", 0.30),
]
MAT = {m[0]: m for m in MATERIALS}
UNIT_COST = {m[0]: m[5] for m in MATERIALS}
MAT_WH = {m[0]: m[7] for m in MATERIALS}
SUP_CUR = {s[0]: s[6] for s in SUPPLIERS}

# BOM：按成品材质 + 加热方式分配各类物料的成本占比，再在类内按权重拆分
TUBE_STAINLESS = [("M001", 0.50), ("M002", 0.30), ("M003", 0.20)]
TUBE_CARBON = [("M004", 0.50), ("M005", 0.30), ("M006", 0.20)]
HARDWARE_WATER = [("M007", 0.25), ("M008", 0.20), ("M009", 0.25), ("M010", 0.15), ("M011", 0.15)]
HARDWARE_ELEC = [("M007", 0.35), ("M008", 0.30), ("M010", 0.20), ("M011", 0.15)]
SURFACE_STAINLESS = [("M019", 0.35), ("M020", 0.35), ("M021", 0.30)]
SURFACE_CARBON = [("M017", 0.55), ("M018", 0.45)]
ELECTRIC = [("M012", 0.20), ("M013", 0.15), ("M014", 0.25), ("M015", 0.20), ("M016", 0.20)]
PACKAGING = [("M022", 0.45), ("M023", 0.20), ("M024", 0.05), ("M025", 0.15), ("M026", 0.15)]


def bom_for(product):
    """返回 [(material_id, 该类成本占比)]。"""
    is_stainless = product["material"] == "不锈钢"
    is_elec = product["heating_type"] == "电热"
    if is_elec:
        cats = {"管材": 0.44, "电器件": 0.36, "五金件": 0.08, "表面处理": 0.05, "包装材料": 0.07}
    elif product["heating_type"] == "水热":
        cats = {"管材": 0.76, "五金件": 0.12, "表面处理": 0.06, "包装材料": 0.06}
    else:
        cats = {"管材": 0.70, "五金件": 0.15, "表面处理": 0.08, "包装材料": 0.07}
    groups = {
        "管材": TUBE_STAINLESS if is_stainless else TUBE_CARBON,
        "五金件": HARDWARE_ELEC if is_elec else HARDWARE_WATER,
        "表面处理": SURFACE_STAINLESS if is_stainless else SURFACE_CARBON,
        "包装材料": PACKAGING,
    }
    if is_elec:
        groups["电器件"] = ELECTRIC
    lines = []
    for cat, share in cats.items():
        for mid, w in groups[cat]:
            lines.append((mid, share * w))
    return lines


# ---------------------------------------------------------------------------
# 日期与取整辅助
# ---------------------------------------------------------------------------
def month_end_dates():
    return [date(2026, m, calendar.monthrange(2026, m)[1]) for m in range(1, 7)]


def month_key(d: date) -> int:
    return d.month


def add_days(d: date, n: int) -> date:
    return d + timedelta(days=n)


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def main():
    rng = random.Random(SEED)

    orders = {r["order_id"]: r for r in read_csv("fact_order.csv")}
    items = read_csv("fact_order_item.csv")
    products = {r["product_id"]: r for r in read_csv("dim_product.csv")}
    customers = {r["customer_id"]: r for r in read_csv("dim_customer.csv")}
    production = read_csv("fact_production.csv")

    # ===== 1. 产品均价（CNY/件）：取历史明细的加权平均（USD×7.2）=====
    price_sum, qty_sum = defaultdict(float), defaultdict(int)
    for it in items:
        o = orders[it["order_id"]]
        rate = FX if o["currency"] == "USD" else 1.0
        price_sum[it["product_id"]] += float(it["amount"]) * rate
        qty_sum[it["product_id"]] += int(it["quantity"])
    price_by_product = {pid: price_sum[pid] / qty_sum[pid] for pid in price_sum if qty_sum[pid]}
    avg_price = sum(price_sum.values()) / sum(qty_sum.values())

    # ===== 2. 生产工单范围：计划完工日期在 2026 年上半年的生产指令 =====
    scope = sorted(
        [p for p in production if "20260101" <= p["plan_done_date_id"] <= "20260630"],
        key=lambda p: (p["plan_done_date_id"], p["production_id"]),
    )
    assert scope, "2026 上半年没有生产指令"

    # 缺料工单：约 12% 的工单，1~2 行物料短供
    shortage_orders = {p["production_id"] for idx, p in enumerate(scope) if idx % 9 == 3}
    shortage_reasons = ["供应商延期", "采购未到货", "安全库存不足", "计划外插单"]

    pm_rows = []
    out_flows = []  # 生产领料流水
    out_month = {m[0]: {mm: 0 for mm in range(1, 7)} for m in MATERIALS}
    out_total_cost = defaultdict(float)

    for p in scope:
        prod = products[p["product_id"]]
        pid = p["product_id"]
        qty = int(p["plan_quantity"])
        unit_price = price_by_product.get(pid, avg_price)
        pr = rng_for(f"cost-ratio-{pid}")
        mat_cost_target = unit_price * qty * 0.56 * pr.uniform(0.95, 1.05)
        plan_done = id2d(p["plan_done_date_id"])
        req_date = max(date(2026, 1, 2), add_days(plan_done, -14))

        lines = bom_for(prod)
        if p["production_id"] in shortage_orders:
            n_short = rng.randint(1, 2)
            short_mats = {mid for mid, _ in rng.sample(lines, n_short)}
        else:
            short_mats = set()

        for mid, share in lines:
            req_qty = max(1, round(mat_cost_target * share / UNIT_COST[mid]))
            if mid in short_mats:
                issued = max(0, round(req_qty * rng.uniform(0.55, 0.88)))
                if issued >= req_qty:
                    issued = req_qty - 1
                shortage = req_qty - issued
                reason = rng.choice(shortage_reasons)
                status = "缺料"
            else:
                issued, shortage, reason, status = req_qty, 0, "", "齐套"
            pm_rows.append({
                "req_id": f"{p['production_id']}-{mid}",
                "production_id": p["production_id"],
                "order_id": p["order_id"],
                "material_id": mid,
                "required_qty": req_qty,
                "issued_qty": issued,
                "shortage_qty": shortage,
                "unit_cost": UNIT_COST[mid],
                "required_date_id": d2id(req_date),
                "kitting_status": status,
                "shortage_reason": reason,
            })
            if issued > 0:
                amt = round(issued * UNIT_COST[mid], 2)
                out_flows.append({
                    "material_id": mid,
                    "warehouse_id": MAT_WH[mid],
                    "flow_date_id": d2id(req_date),
                    "flow_type": "生产领料",
                    "quantity": issued,
                    "amount": amt,
                    "source_id": p["production_id"],
                    "source_type": "生产指令",
                })
                out_month[mid][req_date.month] += issued
                out_total_cost[mid] += amt

    # ===== 3. 物料维度（安全库存按上半年月均需求设定）=====
    material_rows = []
    safety_stock = {}
    for m in MATERIALS:
        mid, name, mtype, spec, unit, cost, sup, wh, sf = m
        avg_month = sum(out_month[mid].values()) / 6.0
        ss = max(50, round(avg_month * sf / 10) * 10)
        safety_stock[mid] = ss
        material_rows.append({
            "material_id": mid, "material_name": name, "material_type": mtype,
            "spec": spec, "unit": unit, "unit_cost": cost,
            "safety_stock": ss, "lead_time_days": MAT_LEAD[mid],
            "supplier_id": sup, "warehouse_id": wh,
        })

    # ===== 4. 采购订单（已到货 + 在途）与采购入库流水 =====
    in_flows = []
    po_rows = []
    po_seq = 0
    # 约 5~6 种物料在 6 月末刻意压到安全库存以下（贴近真实缺料预警场景）
    tight_mats = {m[0] for i, m in enumerate(MATERIALS) if m[0] in safety_stock and i % 5 == 2}

    for m in MATERIALS:
        mid = m[0]
        sup = m[6]
        lead = MAT_LEAD[mid]
        outs = out_month[mid]
        avg_out = sum(outs.values()) / 6.0
        safety = safety_stock[mid]
        # 期初库存：覆盖 1 月需求并留少量安全垫
        opening = max(safety, round(outs[1] + 0.25 * avg_out))
        if mid in tight_mats:
            target_end = max(20, round(safety * 0.82))
        else:
            target_end = max(safety, round(avg_out * 0.75))
        total_out = sum(outs.values())
        needed_in = max(0, total_out + target_end - opening)
        # 2~6 月按当月需求比例分配采购入库量
        weights = {mm: outs[mm] for mm in range(2, 7)}
        wsum = sum(weights.values())
        in_month = {1: 0}
        if wsum > 0 and needed_in > 0:
            raw = {mm: needed_in * weights[mm] / wsum for mm in range(2, 7)}
            in_month.update({mm: int(round(raw[mm])) for mm in range(2, 7)})
            diff = needed_in - sum(in_month.values())
            in_month[6] = max(0, in_month[6] + diff)
        else:
            in_month.update({mm: 0 for mm in range(2, 7)})

        month_plans = []
        for mm in range(2, 7):
            qty_m = in_month[mm]
            if qty_m <= 0:
                continue
            # 少数月份拆成两单
            if qty_m > 1.6 * avg_out and rng.random() < 0.4:
                a = int(round(qty_m * rng.uniform(0.4, 0.6)))
                month_plans.append((mm, a))
                month_plans.append((mm, qty_m - a))
            else:
                month_plans.append((mm, qty_m))
        for mm, qty_m in month_plans:
            actual_target = date(2026, mm, rng.randint(4, 24))
            delay_pick = rng.choices(
                [-4, -2, -1, 0, 1, 2, 5, 9, 14, 20],
                weights=[6, 9, 14, 58, 6, 3, 2, 1, 0.5, 0.5],
            )[0]
            promised = add_days(actual_target, -delay_pick)
            order_date = add_days(promised, -lead)
            if order_date < date(2026, 1, 2):
                order_date = date(2026, 1, 2)
                promised = add_days(order_date, lead)
            actual = add_days(promised, delay_pick)
            if actual > CUTOFF:
                actual = CUTOFF
            if actual < order_date:
                actual = order_date
            actual_id = d2id(actual)
            promised_id = d2id(promised)
            order_id = d2id(order_date)
            delay = (actual - promised).days
            po_seq += 1
            po_id = f"PO-{order_id}-{po_seq:04d}"
            cur = SUP_CUR[sup]
            factor = round(1 + rng.uniform(-0.04, 0.04), 3)
            if cur == "USD":
                unit_p = round(UNIT_COST[mid] / FX * factor, 2)
                amount = round(qty_m * unit_p, 2)
            else:
                amount = round(qty_m * UNIT_COST[mid] * factor, 2)
            reason = ""
            if delay > 0:
                reason = rng.choices(
                    ["供应商排产", "物流延迟", "质量退换", "原料短缺"],
                    weights=[35, 35, 15, 15],
                )[0]
            po_rows.append({
                "po_id": po_id, "supplier_id": sup, "material_id": mid,
                "order_date_id": order_id, "promised_date_id": promised_id,
                "actual_arrival_date_id": actual_id, "quantity": qty_m,
                "currency": cur, "amount": amount,
                "delay_days": delay,
                "is_on_time": "准时" if delay <= 0 else "延期",
                "po_status": "已到货", "delay_reason": reason,
            })
            in_flows.append({
                "material_id": mid, "warehouse_id": MAT_WH[mid],
                "flow_date_id": actual_id, "flow_type": "采购入库",
                "quantity": qty_m, "amount": round(qty_m * UNIT_COST[mid], 2),
                "source_id": po_id, "source_type": "采购单",
            })

    # 在途采购单：6 月下单，承诺到货日在 7 月，截至 6-30 尚未到货
    for idx, m in enumerate(MATERIALS):
        if idx % 3 == 1 or sum(out_month[m[0]].values()) == 0:
            continue
        mid = m[0]
        sup = m[6]
        lead = MAT_LEAD[mid]
        avg_out = sum(out_month[mid].values()) / 6.0
        order_date = date(2026, 6, rng.randint(5, 20))
        promised = add_days(order_date, lead + rng.randint(2, 10))
        if promised <= CUTOFF:
            promised = add_days(CUTOFF, rng.randint(1, 10))
        qty_m = max(1, round(avg_out * rng.uniform(0.4, 0.8)))
        po_seq += 1
        cur = SUP_CUR[sup]
        factor = round(1 + rng.uniform(-0.04, 0.04), 3)
        if cur == "USD":
            amount = round(qty_m * round(UNIT_COST[mid] / FX * factor, 2), 2)
        else:
            amount = round(qty_m * UNIT_COST[mid] * factor, 2)
        po_rows.append({
            "po_id": f"PO-{d2id(order_date)}-{po_seq:04d}",
            "supplier_id": sup, "material_id": mid,
            "order_date_id": d2id(order_date),
            "promised_date_id": d2id(promised),
            "actual_arrival_date_id": "",
            "quantity": qty_m, "currency": cur, "amount": amount,
            "delay_days": "", "is_on_time": "",
            "po_status": "在途", "delay_reason": "",
        })
    po_rows.sort(key=lambda r: (r["order_date_id"], r["po_id"]))
    # 重新编号，使 po_id 与日期有序（先建映射再统一替换，避免新旧编号撞号）
    po_rename = {}
    for i, r in enumerate(po_rows, 1):
        od = date(r["order_date_id"] // 10000, r["order_date_id"] // 100 % 100, r["order_date_id"] % 100)
        new_po = f"PO-{od.strftime('%Y%m%d')}-{i:04d}"
        po_rename[r["po_id"]] = new_po
        r["po_id"] = new_po
    for f in in_flows:
        f["source_id"] = po_rename.get(f["source_id"], f["source_id"])

    # ===== 5. 库存余额：期初按需校正，保证任何时点不出现负库存 =====
    # 先按候选期初模拟，若 1 月需求高峰导致盘中为负：
    #   提高期初库存，同时等量扣减最晚几笔已到货采购（保证期末仍回落到目标水位）。
    flow_events = defaultdict(list)  # mid -> [(date, delta)]
    for f in in_flows:
        flow_events[f["material_id"]].append((id2d(f["flow_date_id"]), f["quantity"]))
    for f in out_flows:
        flow_events[f["material_id"]].append((id2d(f["flow_date_id"]), -f["quantity"]))

    po_by_id = {r["po_id"]: r for r in po_rows}
    inflow_by_po = {f["source_id"]: f for f in in_flows}
    opening_qty = {}
    for m in MATERIALS:
        mid = m[0]
        outs = out_month[mid]
        avg_out = sum(outs.values()) / 6.0
        safety = safety_stock[mid]
        cand = max(safety, round(outs[1] + 0.25 * avg_out))
        bal, min_bal = cand, cand
        for _, delta in sorted(flow_events[mid], key=lambda x: x[0]):
            bal += delta
            min_bal = min(min_bal, bal)
        final = cand
        if min_bal <= 0:
            bump = 1 - min_bal
            final = cand + bump
            # 从最晚到货的已到货采购单开始扣减，抵消 bump，保持期末目标水位
            cands = sorted(
                [r for r in po_rows
                 if r["material_id"] == mid and r["po_status"] == "已到货" and r["quantity"] > 0],
                key=lambda r: (r["actual_arrival_date_id"], r["po_id"]), reverse=True,
            )
            remaining = bump
            for r in cands:
                if remaining <= 0:
                    break
                take = min(int(r["quantity"]), remaining)
                old_q = int(r["quantity"])
                new_q = old_q - take
                r["amount"] = round(float(r["amount"]) * new_q / old_q, 2) if new_q > 0 else 0
                r["quantity"] = new_q
                fl = inflow_by_po[r["po_id"]]
                fl["quantity"] = new_q
                fl["amount"] = round(new_q * UNIT_COST[mid], 2)
                remaining -= take
        opening_qty[mid] = final

    # 清理被扣减为 0 的采购单与入库流水
    po_rows = [r for r in po_rows if not (r["po_status"] == "已到货" and int(r["quantity"]) <= 0)]
    in_flows = [f for f in in_flows if int(f["quantity"]) > 0]

    # 库存流水编号（按日期排序）
    all_flows = in_flows + out_flows
    all_flows.sort(key=lambda f: (f["flow_date_id"], 0 if f["flow_type"] == "采购入库" else 1,
                                  f["source_id"], f["material_id"]))
    for i, f in enumerate(all_flows, 1):
        f["flow_id"] = f"FL-{i:06d}"
    flow_columns = ["flow_id", "material_id", "warehouse_id", "flow_date_id", "flow_type",
                    "quantity", "amount", "source_id", "source_type"]

    # 月度余额快照
    ends = month_end_dates()
    balance_rows = []
    for m in MATERIALS:
        mid = m[0]
        safety = safety_stock[mid]
        cur_qty = opening_qty[mid]
        for i, end in enumerate(ends):
            start_date = date(2026, end.month, 1)
            in_q = sum(f["quantity"] for f in in_flows
                       if f["material_id"] == mid and start_date <= id2d(f["flow_date_id"]) <= end)
            out_q = sum(f["quantity"] for f in out_flows
                        if f["material_id"] == mid and start_date <= id2d(f["flow_date_id"]) <= end)
            begin_qty = cur_qty
            end_qty = begin_qty + in_q - out_q
            assert end_qty >= 0, f"{mid} {end} 库存为负"
            balance_rows.append({
                "balance_id": f"IB-{mid}-{end.strftime('%Y%m')}",
                "material_id": mid, "warehouse_id": MAT_WH[mid],
                "snapshot_date_id": d2id(end),
                "begin_qty": begin_qty,
                "begin_amount": round(begin_qty * UNIT_COST[mid], 2),
                "in_qty": in_q, "out_qty": out_q,
                "end_qty": end_qty,
                "end_amount": round(end_qty * UNIT_COST[mid], 2),
                "safety_stock": safety,
                "is_below_safety": "是" if end_qty < safety else "否",
            })
            cur_qty = end_qty

    # ===== 6. 回款流水（2026 上半年订单）=====
    h1_orders = sorted(
        [o for o in orders.values() if "20260101" <= o["order_date_id"] <= "20260630"],
        key=lambda o: (o["order_date_id"], o["order_id"]),
    )
    order_total = defaultdict(float)
    for it in items:
        order_total[it["order_id"]] += float(it["amount"])

    receipt_rows = []
    receipt_by_order = defaultdict(float)

    def customer_term_days(cust):
        # 账期按客户固定（按月内轮转 30/45/60/90 天，保证逾期分布有层次）
        h = int(hashlib.md5(f"{SEED}-term-{cust['customer_id']}".encode()).hexdigest()[:6], 16)
        return [30, 45, 60, 90][h % 4]

    for o in h1_orders:
        oid = o["order_id"]
        total = round(order_total[oid], 2)
        cur = o["currency"]
        odate = id2d(o["order_date_id"])
        ship = id2d(o["actual_ship_date_id"]) if o["actual_ship_date_id"] else None
        cust = customers[o["customer_id"]]
        r = rng_for(f"pay-{oid}")
        p1 = r.choices([0.2, 0.25, 0.3], weights=[25, 35, 40])[0]
        p2 = r.choices([0.3, 0.35, 0.4], weights=[30, 40, 30])[0]
        p4 = r.choices([0.0, 0.05, 0.1], weights=[45, 35, 20])[0]
        if p1 + p2 + p4 > 0.95:
            p4 = 0.0
        a1 = round(total * p1, 2)
        a2 = round(total * p2, 2)
        a4 = round(total * p4, 2)
        a3 = round(total - a1 - a2 - a4, 2)
        stages = [("预付款", a1, add_days(odate, r.randint(0, 5)))]
        if ship:
            stages += [
                ("发货款", a2, add_days(ship, r.randint(0, 12))),
                ("尾款", a3, add_days(ship, r.randint(30, 65))),
            ]
            if a4 > 0:
                stages.append(("质保金", a4, add_days(ship, 180)))
        method = "电汇"
        if cur == "USD":
            method = r.choices(["电汇", "信用证"], weights=[60, 40])[0]
        seq = 0
        for stage, amt, rdate in stages:
            if amt <= 0 or rdate > CUTOFF:
                continue
            seq += 1
            receipt_rows.append({
                "receipt_id": f"RC-{oid}-{seq:02d}",
                "order_id": oid,
                "customer_id": o["customer_id"],
                "receipt_date_id": d2id(rdate),
                "currency": cur,
                "amount": round(amt, 2),
                "payment_stage": stage,
                "payment_method": method,
            })
            receipt_by_order[oid] += round(amt, 2)
        assert receipt_by_order[oid] <= total + 0.011, f"{oid} 回款超过合同额"

    # ===== 7. 应收账款快照（2026-06-30，仅已发货合同）=====
    receivable_rows = []
    for o in h1_orders:
        oid = o["order_id"]
        if not o["actual_ship_date_id"]:
            continue
        ship = id2d(o["actual_ship_date_id"])
        if ship > CUTOFF:
            continue
        invoice = round(order_total[oid], 2)
        received = round(receipt_by_order[oid], 2)
        outstanding = round(invoice - received, 2)
        if outstanding <= 0:
            continue
        cust = customers[o["customer_id"]]
        term = customer_term_days(cust)
        due = add_days(ship, term)
        overdue = max(0, (CUTOFF - due).days)
        if overdue == 0:
            bucket = "未到期"
        elif overdue <= 30:
            bucket = "逾期30天内"
        elif overdue <= 60:
            bucket = "逾期31-60天"
        else:
            bucket = "逾期60天以上"
        receivable_rows.append({
            "ar_id": f"AR-{oid}",
            "order_id": oid,
            "customer_id": o["customer_id"],
            "snapshot_date_id": SNAP,
            "currency": o["currency"],
            "invoice_amount": invoice,
            "received_amount": received,
            "outstanding_amount": outstanding,
            "due_date_id": d2id(due),
            "overdue_days": overdue,
            "aging_bucket": bucket,
        })

    # ===== 8. 成本毛利（2026 上半年订单的全部明细行）=====
    h1_item_ids = {it["item_id"] for it in items
                   if "20260101" <= orders[it["order_id"]]["order_date_id"] <= "20260630"}
    cost_rows = []
    for it in items:
        if it["item_id"] not in h1_item_ids:
            continue
        o = orders[it["order_id"]]
        pid = it["product_id"]
        rev_amt = round(float(it["amount"]), 2)
        rev_cny = round(rev_amt * FX, 2) if o["currency"] == "USD" else rev_amt
        pr = rng_for(f"margin-{pid}")
        is_finished = products[pid]["product_type"] == "成品"
        base = pr.uniform(0.17, 0.30) if is_finished else pr.uniform(0.11, 0.21)
        ir = rng_for(f"margin-item-{it['item_id']}")
        margin = min(0.38, max(0.06, base + ir.uniform(-0.02, 0.02)))
        total_cost = round(rev_cny * (1 - margin), 2)
        ms = 0.72 + ir.uniform(-0.03, 0.03)
        ls = 0.16 + ir.uniform(-0.02, 0.02)
        material_cost = round(total_cost * ms, 2)
        labor_cost = round(total_cost * ls, 2)
        overhead_cost = round(total_cost - material_cost - labor_cost, 2)
        gross_profit = round(rev_cny - total_cost, 2)
        cost_rows.append({
            "cost_id": f"CT-{it['item_id']}",
            "item_id": it["item_id"], "order_id": it["order_id"],
            "product_id": pid, "currency": o["currency"],
            "revenue_amount": rev_amt, "revenue_cny": rev_cny,
            "material_cost": material_cost, "labor_cost": labor_cost,
            "overhead_cost": overhead_cost, "total_cost": total_cost,
            "gross_profit": gross_profit,
            "gross_margin": round(gross_profit / rev_cny, 4) if rev_cny else "",
        })

    # ===== 9. 落盘 =====
    print("===== step3：生成扩表种子数据（2026 上半年）=====\n")
    supplier_rows = [dict(zip(
        ["supplier_id", "supplier_name", "material_category", "region",
         "supplier_level", "payment_term_days", "currency", "cooperation_status"], s))
        for s in SUPPLIERS]
    warehouse_rows = [dict(zip(["warehouse_id", "warehouse_name", "warehouse_type", "location"], w))
                      for w in WAREHOUSES]

    write_csv("dim_supplier.csv", supplier_rows,
              ["supplier_id", "supplier_name", "material_category", "region",
               "supplier_level", "payment_term_days", "currency", "cooperation_status"])
    write_csv("dim_material.csv", material_rows,
              ["material_id", "material_name", "material_type", "spec", "unit", "unit_cost",
               "safety_stock", "lead_time_days", "supplier_id", "warehouse_id"])
    write_csv("dim_warehouse.csv", warehouse_rows,
              ["warehouse_id", "warehouse_name", "warehouse_type", "location"])
    write_csv("fact_purchase_order.csv", po_rows,
              ["po_id", "supplier_id", "material_id", "order_date_id", "promised_date_id",
               "actual_arrival_date_id", "quantity", "currency", "amount", "delay_days",
               "is_on_time", "po_status", "delay_reason"])
    write_csv("fact_inventory_flow.csv", all_flows, flow_columns)
    write_csv("fact_inventory_balance.csv", balance_rows,
              ["balance_id", "material_id", "warehouse_id", "snapshot_date_id",
               "begin_qty", "begin_amount", "in_qty", "out_qty", "end_qty", "end_amount",
               "safety_stock", "is_below_safety"])
    write_csv("fact_production_material.csv", pm_rows,
              ["req_id", "production_id", "order_id", "material_id", "required_qty",
               "issued_qty", "shortage_qty", "unit_cost", "required_date_id",
               "kitting_status", "shortage_reason"])
    write_csv("fact_receipt.csv", receipt_rows,
              ["receipt_id", "order_id", "customer_id", "receipt_date_id", "currency",
               "amount", "payment_stage", "payment_method"])
    write_csv("fact_receivable.csv", receivable_rows,
              ["ar_id", "order_id", "customer_id", "snapshot_date_id", "currency",
               "invoice_amount", "received_amount", "outstanding_amount", "due_date_id",
               "overdue_days", "aging_bucket"])
    write_csv("fact_order_cost.csv", cost_rows,
              ["cost_id", "item_id", "order_id", "product_id", "currency", "revenue_amount",
               "revenue_cny", "material_cost", "labor_cost", "overhead_cost", "total_cost",
               "gross_profit", "gross_margin"])

    # ===== 10. 关键汇总校验 =====
    def cny(rows, cur_key, amt_key):
        return sum(float(r[amt_key]) * (FX if r[cur_key] == "USD" else 1.0) for r in rows)

    contract_cny = sum(float(it["amount"]) * (FX if orders[it["order_id"]]["currency"] == "USD" else 1.0)
                       for it in items
                       if "20260101" <= orders[it["order_id"]]["order_date_id"] <= "20260630")
    receipt_cny = cny(receipt_rows, "currency", "amount")
    po_arrived = [r for r in po_rows if r["po_status"] == "已到货"]
    po_transit = [r for r in po_rows if r["po_status"] == "在途"]
    po_cny = cny(po_rows, "currency", "amount")
    ar_cny = cny(receivable_rows, "currency", "outstanding_amount")
    overdue_cny = cny([r for r in receivable_rows if r["aging_bucket"] != "未到期"],
                      "currency", "outstanding_amount")
    rev_cny = sum(float(r["revenue_cny"]) for r in cost_rows)
    cost_sum = sum(float(r["total_cost"]) for r in cost_rows)
    gp_sum = sum(float(r["gross_profit"]) for r in cost_rows)

    jan_begin_amt = sum(float(r["begin_amount"]) for r in balance_rows if r["snapshot_date_id"] == 20260131)
    jun_end_amt = sum(float(r["end_amount"]) for r in balance_rows if r["snapshot_date_id"] == 20260630)
    out_amt = sum(float(f["amount"]) for f in out_flows)
    in_amt = sum(float(f["amount"]) for f in in_flows)
    turnover = out_amt / ((jan_begin_amt + jun_end_amt) / 2) if (jan_begin_amt + jun_end_amt) else 0
    below = {r["material_id"] for r in balance_rows
             if r["snapshot_date_id"] == 20260630 and r["is_below_safety"] == "是"}

    prod_ids = {p["production_id"] for p in scope}
    kitted = set()
    for r in pm_rows:
        if r["kitting_status"] == "缺料":
            kitted.add(r["production_id"])
    kitting_rate = 100 * (len(prod_ids) - len(kitted)) / len(prod_ids)
    shortage_amt = sum(float(r["shortage_qty"]) * float(r["unit_cost"]) for r in pm_rows)
    on_time_rate = 100 * sum(1 for r in po_arrived if r["is_on_time"] == "准时") / max(1, len(po_arrived))
    delayed = [r for r in po_arrived if int(r["delay_days"]) > 0]
    avg_delay = sum(int(r["delay_days"]) for r in delayed) / max(1, len(delayed))

    print("\n===== 关键汇总校验 =====")
    print(f"  2026H1 合同额（等值 CNY）      : {contract_cny:,.2f}")
    print(f"  2026H1 回款额（等值 CNY）      : {receipt_cny:,.2f}  回款率 {100*receipt_cny/contract_cny:.1f}%")
    print(f"  应收账款余额（等值 CNY）        : {ar_cny:,.2f}  其中逾期 {overdue_cny:,.2f} ({100*overdue_cny/ar_cny:.1f}%)")
    buckets = defaultdict(int)
    for r in receivable_rows:
        buckets[r["aging_bucket"]] += 1
    print(f"  应收账龄行数                    : {dict(buckets)}")
    print(f"  采购金额（等值 CNY）            : {po_cny:,.2f}  已到货单 {len(po_arrived)} 在途单 {len(po_transit)}")
    print(f"  采购到货及时率                  : {on_time_rate:.1f}%  延期单平均延期 {avg_delay:.1f} 天")
    print(f"  库存：期初金额 {jan_begin_amt:,.2f}  期末金额 {jun_end_amt:,.2f}")
    print(f"  库存：领料出库金额 {out_amt:,.2f}  入库金额 {in_amt:,.2f}  周转率(半年) {turnover:.2f}")
    print(f"  6 月末低于安全库存物料数        : {len(below)}  {sorted(below)}")
    print(f"  工单齐套率                      : {kitting_rate:.1f}%  缺料工单 {len(kitted)}/{len(prod_ids)}  缺料金额 {shortage_amt:,.2f}")
    print(f"  成本：销售收入 {rev_cny:,.2f}  销售成本 {cost_sum:,.2f}  毛利 {gp_sum:,.2f}  毛利率 {100*gp_sum/rev_cny:.1f}%")
    # 自检
    assert receipt_cny <= contract_cny * 1.01, "回款率异常"
    assert 0 < turnover < 20
    print("\n关键汇总校验完成。")


MAT_LEAD = {
    "M001": 14, "M002": 14, "M003": 14, "M004": 10, "M005": 10, "M006": 10,
    "M007": 12, "M008": 12, "M009": 7, "M010": 7, "M011": 10,
    "M012": 20, "M013": 20, "M014": 25, "M015": 18, "M016": 12,
    "M017": 10, "M018": 10, "M019": 7, "M020": 7, "M021": 10,
    "M022": 7, "M023": 5, "M024": 7, "M025": 10, "M026": 5,
}

if __name__ == "__main__":
    main()
