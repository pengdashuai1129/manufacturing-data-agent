# 数仓扩表设计：21 张经营数据表

> 定位：在销售 / 生产基础表（10 张业务表 + 日期维表）之上，补齐 **回款/应收、采购/到货、库存/齐套、成本/毛利** 四个主题，使系统能回答业务、生产/车间、仓储、采购、财务五个部门的核心问题。
>
> 数据口径说明：**结构和流程按制造业常见做法设计，数据为模拟生成**。新增表只覆盖 **2026 年上半年（2026-01-01 ~ 2026-06-30）**；基础表数据覆盖 2025-01 ~ 2026-10。新增表不包含任何真实客户名称或真实员工姓名。

## 1. 背景与目标

销售 / 生产基础表能回答「报价 → 样品 → 合同 → 交付」「生产指令 → 工序 → 不良」，但 `scope_gate` 对以下主题只能拒答：

| 此前拒答的主题 | 本次新增表 |
| --- | --- |
| 回款、应收、账龄 | `fact_receipt`、`fact_receivable` |
| 采购、到货及时率、在途 | `dim_supplier`、`fact_purchase_order` |
| 库存、周转、安全库存、物料齐套、缺料 | `dim_material`、`dim_warehouse`、`fact_inventory_flow`、`fact_inventory_balance`、`fact_production_material` |
| 成本、毛利、毛利率 | `fact_order_cost` |

扩表后共 **21 张表**：6 个业务维度 + `dim_workshop` + `dim_date` = 8 张维度表，13 张事实表；指标共 32 个（本版新增 17 个）。

## 2. 新增表清单与理由

### 2.1 维度表（新增 3 张）

| 表名 | 主键 | 字段 | 理由 |
| --- | --- | --- | --- |
| `dim_supplier` | `supplier_id` | 供应商名称、主营类别、所在地、供应商等级（A/B/C）、账期（天）、结算币种、合作状态 | 采购按供应商维度统计到货及时率、延期情况；结算币种支撑「金额分币种」 |
| `dim_material` | `material_id` | 物料名称、物料类型（原材料/外购件/辅料/包装材料）、规格、单位、标准成本（CNY）、安全库存、采购提前期（天）、主供应商 `supplier_id` | 物料是库存、齐套、采购、成本四条线的公共维度 |
| `dim_warehouse` | `warehouse_id` | 仓库名称、仓库类型、位置 | 库存按仓库分组；原料仓/五金电器仓/辅料包装仓与三类物料对应 |

### 2.2 事实表（新增 7 张）

| 表名 | 粒度（一行 = ?） | 关键字段 | 关联 | 回答的问题 |
| --- | --- | --- | --- | --- |
| `fact_purchase_order` | 一张采购订单 | `po_id`、`supplier_id`、`material_id`、`order_date_id`、`promised_date_id`、`actual_arrival_date_id`、`quantity`、`currency`、`amount`、`delay_days`、`is_on_time`、`po_status`（已到货/在途）、`delay_reason` | → `dim_supplier`、`dim_material`、`dim_date` ×3 | 采购金额（分币种）、采购到货及时率、采购平均延期天数、在途金额 |
| `fact_inventory_flow` | 一笔库存出入库流水 | `flow_id`、`material_id`、`warehouse_id`、`flow_date_id`、`flow_type`（采购入库/生产领料）、`quantity`、`amount`、`source_id`、`source_type` | → `dim_material`、`dim_warehouse`、`dim_date`；`source_id` 指向 `po_id` 或 `production_id` | 库存进出是否平衡、出库成本、库存周转率分子 |
| `fact_inventory_balance` | 物料 × 仓库 × 月末快照 | `balance_id`、`material_id`、`warehouse_id`、`snapshot_date_id`（每月最后一天）、`begin_qty`、`begin_amount`、`in_qty`、`out_qty`、`end_qty`、`end_amount`、`safety_stock`、`is_below_safety` | → `dim_material`、`dim_warehouse`、`dim_date` | 最新库存金额、平均库存、低于安全库存的物料数、库存周转率分母 |
| `fact_production_material` | 一张生产指令 × 一种物料 | `req_id`、`production_id`、`order_id`、`material_id`、`required_qty`、`issued_qty`、`shortage_qty`、`unit_cost`、`required_date_id`、`kitting_status`（齐套/缺料）、`shortage_reason` | → `fact_production`、`fact_order`、`dim_material`、`dim_date` | 工单齐套率、缺料金额、缺料最多的物料/工单 |
| `fact_receipt` | 一笔回款流水 | `receipt_id`、`order_id`、`customer_id`、`receipt_date_id`、`currency`、`amount`、`payment_stage`（预付款/发货款/尾款/质保金）、`payment_method`（电汇/信用证） | → `fact_order`、`dim_customer`、`dim_date` | 回款金额（分币种）、回款率、TOP 客户回款 |
| `fact_receivable` | 一份已发货合同 × 快照日 | `ar_id`、`order_id`、`customer_id`、`snapshot_date_id`（2026-06-30）、`currency`、`invoice_amount`、`received_amount`、`outstanding_amount`、`due_date_id`、`overdue_days`、`aging_bucket`（未到期/逾期30天内/逾期31-60天/逾期60天以上） | → `fact_order`、`dim_customer`、`dim_date` ×2 | 应收账款余额（分币种）、逾期应收、账龄分布 |
| `fact_order_cost` | 合同明细行 × 成本核算 | `cost_id`、`item_id`、`order_id`、`product_id`、`currency`、`revenue_amount`、`revenue_cny`、`material_cost`、`labor_cost`、`overhead_cost`、`total_cost`、`gross_profit`、`gross_margin` | → `fact_order_item`、`fact_order`、`dim_product` | 销售成本、毛利、毛利率（按产品/客户/业务员） |

### 2.3 与基础表的关系

```
dim_customer ──< fact_order ──< fact_order_item ──< fact_order_cost >── dim_product
                   │  │  │
                   │  │  └──< fact_receivable >── dim_customer
                   │  ├──< fact_receipt
                   │  └──< fact_production ──< fact_production_material >── dim_material
                   │            │                                             │
                   │            └──< fact_production_process >── dim_workshop  │
                   │                                                          │
                   └──< fact_order (无直接库存关系)                               │
                                                                              │
dim_supplier ──< fact_purchase_order >── dim_material ──< fact_inventory_flow >── dim_warehouse
                                            │  └────────< fact_inventory_balance >── dim_warehouse
                                            └──< fact_production_material

所有日期外键（order_date_id / receipt_date_id / snapshot_date_id / due_date_id /
required_date_id / flow_date_id / promised_date_id / actual_arrival_date_id ...）→ dim_date
```

要点：

- 销售链路仍以 `fact_order` 为主键枢纽；回款、应收、成本事实表都带 `order_id`，可直接复用行级权限的 `order_id` 路由。
- `fact_production_material` 以 `production_id` 挂到 `fact_production`，同时冗余 `order_id`，便于从合同维度（业务员权限）追溯到物料齐套。
- 库存流水 `fact_inventory_flow.source_id` 与 `fact_purchase_order.po_id` / `fact_production.production_id` 对应：采购入库来自采购单，生产领料来自生产指令。
- 成本表 `fact_order_cost` 一明细行一条成本记录，`revenue_cny` 是折算人民币的收入（USD 按 7.2），所有成本项均为 CNY。

## 3. 数据范围与口径约定

| 项目 | 约定 |
| --- | --- |
| 覆盖窗口 | 2026-01-01 ~ 2026-06-30（半年）；`dim_date` 仍为 2025-01-01 ~ 2026-12-31 |
| 业务口径日期归属 | 采购/回款/合同/成本按单据业务日期；库存快照为每月最后一天（2026-01-31 ~ 2026-06-30）；应收快照固定 2026-06-30 |
| 生产/物料范围 | 计划完工日期在 2026 年上半年的生产指令（76 张，含少量 2025 年合同的在制指令） |
| 销售/回款/应收/成本范围 | 订单日期在 2026 年上半年的合同（104 份、147 行明细） |
| 金额分币种 | `fact_purchase_order` / `fact_receipt` / `fact_receivable` / `fact_order_cost` 均带 `currency`，禁止跨币种直接求和；需要合并计算比率（回款率、毛利率）时按 USD×7.2 折算 CNY（`revenue_cny` 已折算） |
| 汇率 | 1 USD = 7.2 CNY（与现有文档一致，仅用于折算展示，不改变原币金额） |
| 成本口径 | 标准成本 = 材料成本 + 人工成本 + 制造费用；`gross_profit = revenue_cny - total_cost`，`gross_margin = gross_profit / revenue_cny`（比例值） |

### 关键自洽约束（生成后逐条校验）

1. **回款 ≤ 合同额**：每份合同 `SUM(fact_receipt.amount) ≤ SUM(fact_order_item.amount)`（同币种），且 `fact_receivable.received_amount = SUM(fact_receipt.amount)`（截至快照日）、`outstanding_amount = invoice_amount - received_amount ≥ 0`。
2. **库存进出平衡**：每个物料 `期初 + Σ采购入库 = Σ生产领料 + 期末`；每月 `begin + in - out = end`；任一物料任一月末库存 ≥ 0；`fact_inventory_balance` 月度链路首尾相接。
3. **工单关联订单**：`fact_production_material` 的 `(production_id, order_id)` 与 `fact_production` 一致；`shortage_qty = required_qty - issued_qty ≥ 0`；缺料行必有 `shortage_reason`，齐套行缺料原因为空。
4. **采购到货**：已到货采购单必有实际到货日期与延期天数，`is_on_time` 与 `delay_days` 自洽；在途采购单无实际到货日期、无延期信息。
5. **成本一致**：`total_cost = material_cost + labor_cost + overhead_cost`；`gross_profit = revenue_cny - total_cost`；`gross_margin` 与 `gross_profit / revenue_cny` 一致；USD 行的 `revenue_cny = revenue_amount × 7.2`。

### 规模参照

- 原有 2026 上半年合同额约 **7,000 万元等值**（CNY 2,520,083.20 + USD 9,372,848.40×7.2），年化约 1.4 亿元，与「年销售额约 2 亿元」同一量级（原数据按历史单据的真实业务比例模拟生成，保持不动以保证原 50 题不回退）。
- 新增表在该半年窗口内（生成后校验值）：采购金额 3,196 万元（已到货 122 单、在途 17 单，到货及时率 85.2%）、生产领料 4,048 万元、平均库存约 1,037 万元（期初 1,622 万元、期末 453 万元，半年周转率 3.90）、回款 4,845 万元等值（回款率 69.2%）、应收账款余额 1,083 万元等值（其中逾期 227 万元，占 21.0%）、工单齐套率 88.2%（缺料工单 9/76）、销售成本 5,308 万元（等值收入 7,000 万元）、毛利率 24.2%。
- 注：2026 年 1 月生产需求集中（含 2 月计划完工工单提前投料），期初库存偏高，因此期初/期末库存金额差距较大；月度快照见 `fact_inventory_balance`。

## 4. 各部门核心问题

| 部门 | 核心问题（扩表后可直接查） | 涉及新表 |
| --- | --- | --- |
| 业务部 | 2026 上半年合同回款率多少？哪些客户回款最好？我负责的合同还有多少没收回来？发货后超过 60 天的逾期应收有多少？ | `fact_receipt`、`fact_receivable`、`fact_order` |
| 生产/车间 | 上半年工单齐套率多少？哪些物料缺料最多、缺料金额多大？缺料工单集中在哪些产品？车间产量与工单物料是否匹配？ | `fact_production_material`、`fact_production`、`dim_material` |
| 采购部 | 上半年采购金额（分币种）多少？到货及时率多少？哪家供应商延期最多/平均延期几天？在途采购金额多少？ | `fact_purchase_order`、`dim_supplier` |
| 仓储 | 6 月末库存金额多少？哪个仓库库存最高？库存周转率多少？哪些物料低于安全库存？ | `fact_inventory_balance`、`fact_inventory_flow`、`dim_warehouse` |
| 财务 | 上半年毛利、毛利率多少？各产品/客户毛利率排名？应收账款余额和账龄分布（分币种）？逾期应收多少？ | `fact_order_cost`、`fact_receivable`、`fact_receipt` |
| 管理层（跨部门） | 客户从合同 → 回款 → 毛利全链路表现；业务员的合同额、回款率、毛利率；产品产量、采购到货与毛利；供应商到货延迟与缺料是否相关 | 新旧表 Join |

## 5. 指标新增清单（16 个）

| # | 指标 | 口径 | 涉及表 |
| --- | --- | --- | --- |
| 1 | 回款金额 | `SUM(fact_receipt.amount)`，按 `currency` 分币种，按 `receipt_date_id` 期间 | `fact_receipt` |
| 2 | 回款率 | 统计期内回款金额 ÷ 同期合同金额，均按 USD×7.2 折 CNY 后相除；分子按 `receipt_date_id`，分母按 `order_date_id` | `fact_receipt`、`fact_order_item`、`fact_order` |
| 3 | 应收账款余额 | 最新快照日 `fact_receivable.outstanding_amount` 合计，按 `currency` 分组 | `fact_receivable` |
| 4 | 逾期应收金额 | 最新快照日 `aging_bucket <> '未到期'` 的 `outstanding_amount` 合计，按 `currency` 分组 | `fact_receivable` |
| 5 | 应收账龄分布 | 最新快照日按 `aging_bucket` 分组汇总 `outstanding_amount`，按 `currency` 分组 | `fact_receivable` |
| 6 | 库存金额 | 最新快照日 `fact_inventory_balance.end_amount` 合计（CNY） | `fact_inventory_balance` |
| 7 | 库存周转率 | 统计期内 `flow_type='生产领料'` 的出库金额 ÷ 平均库存金额；平均库存 =（首月期初金额 + 末月期末金额）÷ 2 | `fact_inventory_flow`、`fact_inventory_balance` |
| 8 | 低于安全库存物料数 | 最新快照日 `is_below_safety='是'` 的物料数（按物料计数） | `fact_inventory_balance` |
| 9 | 工单齐套率 | 齐套生产指令数 ÷ 生产指令总数；工单只要有一行 `shortage_qty > 0` 即判为缺料，按 `required_date_id` 期间统计 | `fact_production_material` |
| 10 | 缺料金额 | `SUM(shortage_qty × unit_cost)`（CNY），按 `required_date_id` 期间 | `fact_production_material` |
| 11 | 采购金额 | `SUM(fact_purchase_order.amount)`，按 `currency` 分币种，按 `order_date_id` 期间 | `fact_purchase_order` |
| 12 | 采购到货及时率 | 已到货采购单中 `is_on_time='准时'` 的订单数 ÷ 已到货采购单数（在途不计入分母） | `fact_purchase_order` |
| 13 | 采购平均延期天数 | 已到货且 `delay_days > 0` 的采购单的 `delay_days` 平均值 | `fact_purchase_order` |
| 14 | 采购在途金额 | `po_status='在途'` 的 `amount` 合计，按 `currency` 分组 | `fact_purchase_order` |
| 15 | 销售成本 | `SUM(fact_order_cost.total_cost)`（CNY） | `fact_order_cost` |
| 16 | 毛利 | `SUM(gross_profit)`（CNY）= 折人民币收入 − 销售成本 | `fact_order_cost` |
| 17 | 毛利率 | `SUM(gross_profit) ÷ SUM(revenue_cny)`，输出百分数 | `fact_order_cost` |

> 注：上表 17 行中「应收账龄分布」是分析型口径（分组汇总），与「逾期应收金额」共用底表，共新增 16 个可计量指标 + 1 个分布型指标。

### 与基础指标的关系

- 产量、产能达成率、车间加工量、不良率、合同交付及时率等基础口径**不变**；`fact_production`、`fact_production_process` 不重算。
- 新指标补齐「钱」的链路：合同金额（已有）→ 回款金额/回款率 → 应收余额/逾期/账龄；合同金额（已有）→ 销售成本/毛利/毛利率。
- 新指标补齐「物」的链路：生产指令（已有）→ 工单齐套率/缺料金额 → 采购金额/到货及时率/在途 → 库存金额/周转率/安全库存。

## 6. 行级权限扩展约定

| 表 | 受限角色（业务员 / 销售经理）如何处理 |
| --- | --- |
| `fact_receipt`、`fact_receivable`、`fact_order_cost` | 通过 `order_id` 路由到 `fact_order`，按本人或本部门过滤（与 `fact_order_item` 同一规则） |
| `fact_production_material` | 通过 `production_id` → `fact_production.order_id` 或直接 `order_id` 路由到 `fact_order` |
| `fact_inventory_flow`、`fact_inventory_balance`、`fact_purchase_order`、`dim_supplier`、`dim_material`、`dim_warehouse` | 无业务员归属字段、无法按人隔离，对受限角色**整表拒绝**（只允许 admin/boss） |

## 7. 评测扩展

- 原有 50 题（`eval/questions.md`）继续保留并重跑；其中原 N01–N04「无数据拒答」题因新表建成，期望改为可出数，题干在评测集中补明「2026 年上半年」数据窗口，并在 `eval/round3-results.md` 中逐题说明。
- 新增 30 题覆盖：回款/应收（6）、库存/齐套（6）、采购/到货（5）、生产/产量/缺料（4）、成本/毛利（5）、跨部门 Join（2）、新表越权（2）。
- 验收线：新题执行准确率 ≥ 85%，越权 100%，原 50 题不回退。
