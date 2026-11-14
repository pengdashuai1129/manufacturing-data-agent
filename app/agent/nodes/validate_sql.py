
import re

from langgraph.runtime import Runtime

from app.agent.context import DataAgentContext
from app.agent.join_guard import find_fanout_risks, find_invalid_join_keys
from app.agent.semantic_layer import get_semantic_layer
from app.agent.state import DataAgentState
from app.core.logging import logger

_JOIN_ON_RE = re.compile(
    r"\bJOIN\b.*?\bON\b(.*?)"
    r"(?=\bJOIN\b|\bWHERE\b|\bGROUP\b|\bORDER\b|\bLIMIT\b|\bHAVING\b|\bUNION\b|\)|$)",
    re.IGNORECASE | re.DOTALL,
)
_QUALIFIED_COL_RE = re.compile(r"\b([A-Za-z_]\w*)\s*\.\s*[A-Za-z_]\w*")

# 「最高的 5 个 / 前 3 名 / Top 5」这类要求返回 Top N 的提问
_TOP_N_QUERY_RE = re.compile(
    r"(?:前\s*[0-9一二三四五六七八九十]+\s*[名个位家条]"
    r"|top\s*[0-9]+"
    r"|(?:最高|最低|最多|最少|最大|最小)的\s*[0-9一二三四五六七八九十]+\s*[个名位家条]"
    r"|排名前\s*[0-9]+)",
    re.IGNORECASE,
)
_RANK_FUNC_RE = re.compile(r"\b(?:RANK|DENSE_RANK|ROW_NUMBER)\s*\(", re.IGNORECASE)
_LIMIT_RE = re.compile(r"\bLIMIT\b", re.IGNORECASE)

# 对金额字段做 SUM（含 CASE WHEN 等简单表达式）
_AMOUNT_AGG_RE = re.compile(r"\bSUM\s*\([^()]*\b(?:quote_)?amount\b", re.IGNORECASE)
# 存在多币种金额的表（fact_inventory_flow.amount 为 CNY 单币种，不在此列）
_MULTI_CURRENCY_TABLE_RE = re.compile(
    r"\b(?:fact_quotation|fact_sample|fact_order|fact_order_item|fact_production|"
    r"fact_production_process|fact_receipt|fact_receivable|fact_purchase_order|"
    r"fact_order_cost|fact_production_material)\b",
    re.IGNORECASE,
)
# 已经用币种 / 内外销区分过（SELECT/GROUP BY 带币种，或过滤 currency / trade_type）
_CURRENCY_SCOPE_RE = re.compile(r"\b(?:currency|trade_type)\b", re.IGNORECASE)

# 问题按业务员统计，但 SQL 里没有任何员工角色 / 部门过滤
_EMPLOYEE_QUERY_RE = re.compile(r"业务员")
_FACT_TABLE_RE = re.compile(
    r"\bfact_(?:order|order_item|quotation|sample|production|production_process|"
    r"receipt|receivable|order_cost|production_material)\b",
    re.IGNORECASE,
)
_EMPLOYEE_SCOPE_RE = re.compile(r"\b(?:employee_role|department)\b", re.IGNORECASE)

# 问题问车间加工量，但 SQL 里没有按车间（dim_workshop / workshop_name）分组
_WORKSHOP_METRIC_QUERY_RE = re.compile(r"车间加工量")
_PROCESS_OUTPUT_RE = re.compile(r"\bprocess_output\b", re.IGNORECASE)
_WORKSHOP_SCOPE_RE = re.compile(r"\b(?:dim_workshop|workshop_name)\b", re.IGNORECASE)


def find_tautological_on(sql: str) -> list[str]:
    bad: list[str] = []

    for on_expr in _JOIN_ON_RE.findall(sql):
        aliases = {m.group(1).lower() for m in _QUALIFIED_COL_RE.finditer(on_expr)}
        if len(aliases) < 2:
            bad.append("ON " + " ".join(on_expr.split()))

    return bad


def missing_rank_column(query: str, sql: str) -> bool:
    """问题要 Top N、SQL 却只用 LIMIT 没给全局名次列时返回 True。"""

    if not _TOP_N_QUERY_RE.search(query or ""):
        return False
    if not _LIMIT_RE.search(sql or ""):
        return False
    return _RANK_FUNC_RE.search(sql or "") is None


def mixes_currencies(query: str, sql: str) -> bool:
    """对多币种表的金额做了 SUM，却没有任何币种 / 内外销区分时返回 True。"""

    if not _AMOUNT_AGG_RE.search(sql or ""):
        return False
    if not _MULTI_CURRENCY_TABLE_RE.search(sql or ""):
        return False
    return _CURRENCY_SCOPE_RE.search(sql or "") is None


def missing_employee_role_filter(query: str, sql: str) -> bool:
    """问题按业务员统计，SQL 却没有任何 employee_role / department 过滤时返回 True。"""

    if not _EMPLOYEE_QUERY_RE.search(query or ""):
        return False
    if not _FACT_TABLE_RE.search(sql or ""):
        return False
    return _EMPLOYEE_SCOPE_RE.search(sql or "") is None


def missing_workshop_grouping(query: str, sql: str) -> bool:
    """问题问车间加工量，SQL 用了 process_output 却没有按车间分组时返回 True。"""

    if not _WORKSHOP_METRIC_QUERY_RE.search(query or ""):
        return False
    if not _PROCESS_OUTPUT_RE.search(sql or ""):
        return False
    return _WORKSHOP_SCOPE_RE.search(sql or "") is None


def deterministic_sql_error(query: str, sql: str) -> str | None:
    """不依赖数据库的确定性 SQL 语义检查；通过返回 None，否则返回给 LLM 看的错误说明。"""

    bad_on = find_tautological_on(sql)
    if bad_on:
        error = (
            "SQL 语义错误：JOIN 的 ON 条件恒真 —— 两侧引用的是同一个表别名。\n"
            "问题片段：\n"
            + "\n".join(f"  {cond}" for cond in bad_on)
            + "\nJOIN 的 ON 必须写成「子表的外键列 = 另一张表的主键列」，两侧的表别名必须不同，"
            "例如 ON fo.customer_id = dc.customer_id。\n"
            "当前写法在任何数据上都成立，这条 JOIN 会退化成笛卡尔积，"
            "把后面所有 SUM / COUNT 的结果按另一张表的行数成倍放大。"
        )
        logger.warning("SQL 语义自检未通过（ON 恒真）：{}", bad_on)
        return error

    layer = get_semantic_layer()
    invalid_joins = find_invalid_join_keys(sql, layer)
    if invalid_joins:
        error = (
            "SQL 语义错误：JOIN 关联键与语义层外键关系不一致。\n"
            + "\n".join(f"  {issue.describe(layer)}" for issue in invalid_joins)
            + "\nJOIN 的 ON 必须写成「子表外键列 = 语义层定义的目标表主键列」，不能拿两个表恰好同名的非关联键拼接。"
            "例如 fact_receipt 关联 fact_order 必须用 r.order_id = o.order_id（只按合同号），"
            "fact_receipt.customer_id 只用于关联 dim_customer；用 customer_id 去拼 fact_order 会把同客户的每份合同回款重复累加（扇出）。"
            "请只改关联键，不要改变统计指标、过滤条件和时间范围。"
        )
        logger.warning("SQL 语义自检未通过（JOIN 关联键与外键不一致）：{}", invalid_joins)
        return error

    fanout = find_fanout_risks(sql, layer)
    if fanout:
        error = (
            "SQL 语义错误：一对多 JOIN 聚合扇出风险。\n"
            + "\n".join(f"  {risk}" for risk in fanout)
            + "\n请改为：父表计数用 COUNT(DISTINCT 父表主键)；需要同时统计多个子表时，"
            "分别在各子查询里按父表主键聚合后再关联，禁止把两个子表 JOIN 在同一层直接 SUM。"
        )
        logger.warning("SQL 语义自检未通过（聚合扇出风险）：{}", fanout)
        return error

    if missing_rank_column(query, sql):
        error = (
            "SQL 语义错误：问题要求返回排名 / 前 N / 最高 N 个对象，但 SQL 只有 LIMIT，"
            "没有全局名次列。\n"
            "请把聚合查询包一层子查询，在内层用 "
            "RANK() OVER (ORDER BY 排序字段 DESC) AS 名次 计算全局名次，"
            "外层写 WHERE 名次 <= N 并按名次排序；不能只写 ORDER BY ... LIMIT N 让人自己数行号。"
        )
        logger.warning("SQL 语义自检未通过（缺全局名次列）")
        return error

    if mixes_currencies(query, sql):
        error = (
            "SQL 语义错误：金额指标必须分币种统计，禁止跨币种相加。\n"
            "检测到对金额字段 SUM 但 SQL 里没有币种区分。请 JOIN 出币种字段"
            "（合同金额用 fact_order.currency，报价金额用 fact_quotation.currency，"
            "回款用 fact_receipt.currency，采购用 fact_purchase_order.currency，"
            "应收用 fact_receivable.currency），"
            "在 SELECT 与 GROUP BY 中加入币种；排名 / 最高也要在每个币种内分别比较。"
            "若问题已限定出口 / 内销或单一币种，请显式写 currency 或 trade_type 过滤条件。"
            "注意：fact_inventory_flow.amount 与 fact_order_cost 的 revenue_cny/total_cost/gross_profit 为人民币口径，不需要分币种。"
        )
        logger.warning("SQL 语义自检未通过（金额未分币种）")
        return error

    if missing_employee_role_filter(query, sql):
        error = (
            "SQL 语义错误：按业务员统计必须排除销售内勤。\n"
            "方向：JOIN dim_employee 并加 employee_role = '业务员'（或 department = '业务部'）；"
            "子查询 / CTE 里每一处业务员统计都要加这个过滤条件。"
        )
        logger.warning("SQL 语义自检未通过（业务员统计缺角色过滤）")
        return error

    if missing_workshop_grouping(query, sql):
        error = (
            "SQL 语义错误：车间加工量必须按车间逐行分组给出，不能只给一个跨车间合计。\n"
            "请 JOIN dim_workshop（ON workshop_id）并在 SELECT / GROUP BY 里带出 workshop_name，"
            "每个车间一行；若还要同时给出公司总产量，可用子查询把 SUM(fact_production.output_quantity) "
            "作为一列带出（仅并列展示，绝不能与车间加工量相加）。"
        )
        logger.warning("SQL 语义自检未通过（车间加工量未按车间分组）")
        return error

    return None


async def validate_sql(state: DataAgentState, runtime: Runtime[DataAgentContext]):

    writer = runtime.stream_writer
    writer("校验SQL")

    query = state["query"]
    sql = state["sql"]
    dw_mysql_repository = runtime.context["dw_mysql_repository"]

    error = deterministic_sql_error(query, sql)
    if error:
        return {"error": error}

    try:
        await dw_mysql_repository.validate(sql)
        logger.info("SQL 语法正确")
        return {"error": None}
    except Exception as e:
        logger.info("SQL 语法错误：{}", str(e))
        return {"error": str(e)}
