"""前置守卫节点：模糊问题先澄清，无数据问题明确拒答，别名 / 相对时间指代先解析。

放在图的最前面（召回之前）：

    START → scope_gate → (query) → extract_keywords → ...
                       → (clarify / no_data) → END

三类问题在这里直接给出自然语言回答，不下发到 SQL 生成流水线：
- clarify：问题口径不明确，先反问澄清，不擅自拍口径出数；
- no_data：问到数仓没有的表/字段（售后/退货、工资薪酬、税费、净利润、现金流等），
  或年份超出 dim_date / 新增表覆盖范围，明确说明没有该数据，不生成 SQL 编造。

确定性规则（关键词 / 年份范围 / 员工别名与权限 / 相对时间 / 模糊动词）先做硬拦截，
其余交给 LLM 分类；LLM 输出无法解析时保守放行到 query 分支，不阻塞正常问数。

「已建模字段 / 指标 / 表」清单从语义层 conf/meta_config.yaml 自动生成（semantic_layer），
不手写，避免漏列字段导致误拒答（defect_type 类问题）。
"""

import json
import re
from datetime import date

from langgraph.runtime import Runtime

from app.agent.context import DataAgentContext
from app.agent.llm import llm
from app.agent.references import (
    build_alias_keywords,
    build_query_hints,
    build_self_hint,
    build_vague_action_clarify,
    check_mention_permission,
    is_self_reference_query,
    is_vague_action_query,
    resolve_employee_mentions,
    resolve_relative_time,
)
from app.agent.semantic_layer import (
    find_modeled_term,
    get_semantic_layer,
    modeled_fields_text,
    modeled_metrics_text,
    modeled_tables_text,
)
from app.agent.state import DataAgentState
from app.core.logging import logger
from app.prompt.prompt_loader import load_prompt

ANSWER_TYPE_CLARIFY = "clarify"
ANSWER_TYPE_NO_DATA = "no_data"

DATE_RANGE_START_YEAR = 2025
DATE_RANGE_END_YEAR = 2026
EXTENDED_TABLES_START = 20260101
EXTENDED_TABLES_END = 20260630

_YEAR_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})\s*年")

# 新表（2026 上半年覆盖）主题关键词：用于拦截 2025 年等无数据年份的提问
_EXTENDED_TOPIC_RE = re.compile(
    r"回款|收款|到账|应收|账龄|逾期|库存|齐套|缺料|物料|采购|供应商|到货|在途|入库|领料|"
    r"毛利|成本|利润|周转|安全库存|销售成本",
    re.IGNORECASE,
)

# 真正没有数据的主题（扩表后仍无表 / 无字段）。命中即拒答，不进入 SQL 生成。
_MISSING_RULES: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"售后|退货|退款|投诉|客服|质量索赔|工资|薪酬|税费|税金|所得税|净利|净利润|"
            r"现金流|银行流水|贷款|融资|利息|净资产|资产负债",
            re.IGNORECASE,
        ),
        "当前数仓没有售后 / 退货、工资薪酬、税费、净利润、现金流或资产负债等数据，无法回答该问题，"
        "也不会用其他指标代替。现有数据可以回答：合同与交付、回款与应收账龄、采购到货、库存与齐套、"
        "生产产量与工序、销售成本与毛利。",
    ),
]

# LLM 以「没有某字段」为由拒答时的兜底：若问题里的概念能在语义层找到，强制放行到 SQL 生成
_MISSING_FIELD_CLAIM_RE = re.compile(
    r"(?:没有|不存在|缺少|未建模|未收录|无)[^。；;\n]{0,20}(?:字段|列)"
    r"|(?:字段|列)[^。；;\n]{0,12}(?:不存在|未建模|未收录|没有)"
)
_COVERAGE_LIMIT_RE = re.compile(r"覆盖|年份|期间|上半年|下半年|超出|范围|2025|只到|截至")


def _no_data_by_missing_topic(query: str) -> str | None:
    for pattern, reply in _MISSING_RULES:
        if pattern.search(query):
            return reply
    return None


def _no_data_by_year_range(query: str) -> str | None:
    for match in _YEAR_RE.finditer(query):
        year = int(match.group(1))
        if year < DATE_RANGE_START_YEAR or year > DATE_RANGE_END_YEAR:
            return (
                f"日期维度 dim_date 只覆盖 {DATE_RANGE_START_YEAR}-01-01 ~ "
                f"{DATE_RANGE_END_YEAR}-12-31，{year} 年超出日期维度范围，没有数据可查。"
                f"可以改查 {DATE_RANGE_START_YEAR} 或 {DATE_RANGE_END_YEAR} 年的数据。"
            )
        if year == 2025 and _EXTENDED_TOPIC_RE.search(query):
            return (
                "新增的采购、库存、齐套、回款、应收、成本毛利等数据只覆盖 2026 年上半年"
                "（2026-01-01 ~ 2026-06-30），2025 年没有这些主题的数据，无法按 2025 年统计。"
                "可以改查 2026 年上半年的数据；合同、报价、样品、生产与工序数据仍可查 2025 年。"
            )
    return None


# 只问一个笼统金额、没有任何分组维度 / 币种限定：需先反问币种口径（系统不会擅自跨币种相加）
_AMBIGUOUS_AMOUNT_RE = re.compile(
    r"(?:合同金额|报价金额|成交金额|回款金额|采购金额|应收账款余额|逾期应收(?:金额)?|应收余额)"
    r".{0,12}(?:是多少|多少|多少钱|如何|怎么样)",
    re.IGNORECASE,
)
_AMOUNT_SCOPE_RE = re.compile(
    r"各|每|按|分|币种|出口|内销|美元|人民币|USD|CNY|客户|业务员|产品|供应商|物料|仓库|车间|"
    r"排名|最高|最低|占比|趋势|月度|按季",
    re.IGNORECASE,
)


def _clarify_ambiguous_amount(query: str) -> str | None:
    if not _AMBIGUOUS_AMOUNT_RE.search(query or ""):
        return None
    if _AMOUNT_SCOPE_RE.search(query or ""):
        return None
    today = date.today()
    prefix = ""
    if "上个月" in query:
        year = today.year if today.month > 1 else today.year - 1
        month = today.month - 1 if today.month > 1 else 12
        prefix = f"按今天（{today.strftime('%Y-%m-%d')}），「上个月」指 {year} 年 {month} 月。"
    return (
        prefix
        + "金额按单据自身币种（CNY / USD）计价，跨币种不能相加，请确认您想看哪个币种口径："
        "①仅 CNY；②仅 USD；③分币种分别列出。"
    )


def _parse_llm_decision(text: str) -> dict | None:
    cleaned = (text or "").strip()
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE | re.DOTALL)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        data = json.loads(cleaned[start : end + 1])
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def build_scope_gate_prompt(
    query: str,
    today: date | None = None,
    query_hints: str | None = None,
    watermark: dict | None = None,
) -> str:
    """用语义层自动生成的清单渲染 scope_gate 提示词。"""

    layer = get_semantic_layer()
    today_text = (today or date.today()).strftime("%Y-%m-%d")
    hints_text = query_hints or "（无）"
    facts = (watermark or {}).get("facts") or {}
    base_window = (
        f"{facts.get('base_start')} ~ {facts.get('base_end')}"
        if facts.get("base_start") and facts.get("base_end")
        else "2025-01 ~ 2026-10"
    )
    extended_window = (
        f"{facts.get('extended_start')} ~ {facts.get('extended_end')}"
        if facts.get("extended_start") and facts.get("extended_end")
        else "2026-01-01 ~ 2026-06-30"
    )
    snapshot_bits = []
    if facts.get("receivable_snapshot"):
        snapshot_bits.append(f"应收最新快照为 {facts['receivable_snapshot']}")
    if facts.get("inventory_snapshot"):
        snapshot_bits.append(f"库存最新快照为 {facts['inventory_snapshot']}")
    snapshot_text = "、".join(snapshot_bits) or "应收/库存最新快照为 2026-06-30"
    # 替换顺序：先放自动生成的清单 / 提示，最后才替换 {query}，避免问题文本里的花括号被二次替换
    return (
        load_prompt("scope_gate")
        .replace("{table_count}", str(len(layer.tables)))
        .replace("{metric_count}", str(len(layer.metrics)))
        .replace("{column_count}", str(layer.column_count))
        .replace("{modeled_tables}", modeled_tables_text(layer))
        .replace("{modeled_metrics}", modeled_metrics_text(layer))
        .replace("{modeled_fields}", modeled_fields_text(layer))
        .replace("{today}", today_text)
        .replace("{query_hints}", hints_text)
        .replace("{base_window}", base_window)
        .replace("{extended_window}", extended_window)
        .replace("{snapshot_text}", snapshot_text)
        .replace("{query}", query)
    )


async def _load_employees(runtime: Runtime[DataAgentContext]) -> list[dict]:
    try:
        dw_mysql_repository = runtime.context["dw_mysql_repository"]
        return await dw_mysql_repository.list_employees()
    except Exception as e:
        logger.warning("读取 dim_employee 失败，跳过别名指代解析：{}: {}", type(e).__name__, e)
        return []


async def _load_watermark(runtime: Runtime[DataAgentContext]) -> dict | None:
    try:
        from app.services.watermark_service import get_watermark

        return await get_watermark(runtime.context["dw_mysql_repository"])
    except Exception as e:
        logger.warning("读取数据水位失败，使用默认覆盖说明：{}: {}", type(e).__name__, e)
        return None


def _query_response(
    query_hints: str, alias_keywords: list[str]
) -> dict:
    return {
        "answer_type": None,
        "answer": None,
        "query_hints": query_hints or None,
        "alias_keywords": alias_keywords or None,
    }


async def scope_gate(state: DataAgentState, runtime: Runtime[DataAgentContext]):

    writer = runtime.stream_writer
    writer("判断问题口径")

    query = state["query"]
    today = date.today()

    # 1. 员工别名 / 姓名指代 + 权限（别名不绕过权限，越权直接拒绝）
    employees = await _load_employees(runtime)
    user = runtime.context["user"]
    mentions = resolve_employee_mentions(query, employees)
    if mentions:
        check_mention_permission(user, mentions, employees)
    rel_time = resolve_relative_time(query, today)
    self_hint = (
        build_self_hint(user, employees)
        if (not mentions and is_self_reference_query(query))
        else None
    )
    query_hints = build_query_hints(mentions, rel_time, today, self_hint=self_hint)
    alias_keywords = build_alias_keywords(mentions)
    if query_hints:
        logger.info("指代消解命中：{}", query_hints.replace("\n", " | "))

    keyword_reply = _no_data_by_missing_topic(query)
    if keyword_reply:
        logger.info("前置守卫：问题命中真正缺失主题规则，直接拒答")
        return {
            "answer_type": ANSWER_TYPE_NO_DATA,
            "answer": keyword_reply,
        }

    year_reply = _no_data_by_year_range(query)
    if year_reply:
        logger.info("前置守卫：问题年份超出日期维度范围，直接拒答")
        return {
            "answer_type": ANSWER_TYPE_NO_DATA,
            "answer": year_reply,
        }

    # 2. 模糊动词（做了多少 / 干了多少）且没写指标口径：先反问澄清，不拍口径
    if is_vague_action_query(query):
        logger.info("前置守卫：模糊动词口径不明，命中确定性澄清规则")
        return {
            "answer_type": ANSWER_TYPE_CLARIFY,
            "answer": build_vague_action_clarify(mentions, rel_time, today),
        }

    clarify_reply = _clarify_ambiguous_amount(query)
    if clarify_reply:
        logger.info("前置守卫：金额问题未限定币种 / 分组，先反问澄清")
        return {
            "answer_type": ANSWER_TYPE_CLARIFY,
            "answer": clarify_reply,
        }

    prompt = build_scope_gate_prompt(
        query, today, query_hints, watermark=await _load_watermark(runtime)
    )

    try:
        response = await llm.ainvoke(prompt)
        content = response.content if hasattr(response, "content") else str(response)
    except Exception as e:
        logger.warning("前置守卫 LLM 调用失败，保守放行到 SQL 生成：{}: {}", type(e).__name__, e)
        return _query_response(query_hints, alias_keywords)

    decision = _parse_llm_decision(content)
    if not decision:
        logger.warning("前置守卫输出无法解析，保守放行到 SQL 生成：{}", str(content)[:200])
        return _query_response(query_hints, alias_keywords)

    action = str(decision.get("action") or "query").strip().lower()
    reply = str(decision.get("reply") or "").strip()

    if action == ANSWER_TYPE_NO_DATA and reply:
        modeled_term = find_modeled_term(query)
        if (
            modeled_term
            and _MISSING_FIELD_CLAIM_RE.search(reply)
            and not _COVERAGE_LIMIT_RE.search(reply)
        ):
            logger.warning(
                "前置守卫误拒答已拦截：语义层存在已建模概念「{}」，LLM 却答没有该字段，改为放行 query",
                modeled_term,
            )
            return _query_response(query_hints, alias_keywords)

    if action in (ANSWER_TYPE_CLARIFY, ANSWER_TYPE_NO_DATA) and reply:
        logger.info("前置守卫：action={} reply={}", action, reply)
        return {"answer_type": action, "answer": reply}

    logger.info("前置守卫：问题可查数，进入召回流水线")
    return _query_response(query_hints, alias_keywords)
