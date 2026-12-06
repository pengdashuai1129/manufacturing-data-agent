"""答复口径说明：把「这条回答按什么口径出数」压缩成一小段确定性文字。

四部分：
- 指标定义：只取 filter_metric 命中的指标名，再从语义层 conf/meta_config.yaml
  读定义与计算公式（不采用模型改写，语义层里没有的指标名直接跳过，不编造）；
- 币种：结果行里的币种列 → SQL 里的币种字面量 → 指标定义里的币种口径；
- 时间范围：SQL 里的日期字面量 / year、quarter、month 条件 / 最新快照；
  推导不出来就写「未限定时间范围」，不猜；
- 数据水位：复用 watermark_service 的结果（由调用方传入）。

没有任何指标命中时返回 None：前端只显示数据水位，不展示口径定义。
"""

from functools import lru_cache
import re

from app.agent.semantic_layer import load_meta_config
from app.core.logging import logger

FORMULA_MAX_LEN = 160

_DATE_ID_RE = re.compile(
    r"(?<!\d)(20\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01]))(?!\d)"
)
_ISO_DATE_RE = re.compile(r"(?<!\d)(20\d{2})-(\d{2})-(\d{2})(?!\d)")
_YEAR_EQ_RE = re.compile(r"\byear\s*=\s*['\"]?(20\d{2})['\"]?", re.IGNORECASE)
_YEAR_IN_RE = re.compile(r"\byear\s+IN\s*\(([^)]*)\)", re.IGNORECASE)
_YEAR_BETWEEN_RE = re.compile(
    r"\byear\s+BETWEEN\s+['\"]?(20\d{2})['\"]?\s+AND\s+['\"]?(20\d{2})['\"]?",
    re.IGNORECASE,
)
_QUARTER_EQ_RE = re.compile(r"\bquarter\s*=\s*['\"]?(Q[1-4])['\"]?", re.IGNORECASE)
_QUARTER_IN_RE = re.compile(r"\bquarter\s+IN\s*\(([^)]*)\)", re.IGNORECASE)
_MONTH_EQ_RE = re.compile(r"\bmonth\s*=\s*(\d{1,2})\b", re.IGNORECASE)
_MONTH_BETWEEN_RE = re.compile(
    r"\bmonth\s+BETWEEN\s+(\d{1,2})\s+AND\s+(\d{1,2})", re.IGNORECASE
)
_MONTH_IN_RE = re.compile(r"\bmonth\s+IN\s*\(([^)]*)\)", re.IGNORECASE)

_SQL_CURRENCY_EQ_RE = re.compile(
    r"(?:currency|币种)\s*=\s*['\"]([A-Za-z]{3})['\"]", re.IGNORECASE
)
_SQL_CURRENCY_IN_RE = re.compile(
    r"(?:currency|币种)\s+IN\s*\(([^)]*)\)", re.IGNORECASE
)
_CURRENCY_CODE_RE = re.compile(r"[A-Za-z]{3}")

_CURRENCY_ROW_KEYS = {"currency", "币种", "币别", "结算币种"}


def _clean_markdown(text: str) -> str:
    return (text or "").replace("**", "").strip()


def split_metric_definition(description: str | None) -> tuple[str, str]:
    """把语义层里的指标描述拆成「定义」与「计算公式」。

    描述由 YAML 折叠为一段；⚠️ 之后是补充注意事项，不进小字。
    """

    text = (description or "").strip()
    if not text:
        return "", ""
    main = _clean_markdown(text.split("⚠️", 1)[0].strip())
    match = re.search(r"计算公式\s*[:：]\s*", main)
    if not match:
        return main, ""
    definition = main[: match.start()].strip()
    formula = re.sub(r"\s+", " ", main[match.end() :]).strip()
    if len(formula) > FORMULA_MAX_LEN:
        formula = formula[: FORMULA_MAX_LEN - 1].rstrip() + "…"
    return definition, formula


@lru_cache(maxsize=1)
def _metric_definitions() -> dict[str, dict]:
    config = load_meta_config()
    definitions: dict[str, dict] = {}
    for metric in config.metrics or []:
        name = (metric.name or "").strip()
        if not name:
            continue
        description = metric.description or ""
        definition, formula = split_metric_definition(description)
        definitions[name] = {
            "name": name,
            "definition": definition,
            "formula": formula,
            "description": description,
        }
    return definitions


def _fmt_date_id(value: int) -> str:
    text = str(value)
    return f"{text[0:4]}-{text[4:6]}-{text[6:8]}"


def _parse_int_list(raw: str) -> list[int]:
    return [int(token) for token in re.findall(r"\d+", raw or "")]


def _parse_q_list(raw: str) -> list[str]:
    return [q.upper() for q in re.findall(r"Q[1-4]", raw or "", re.IGNORECASE)]


def _merge_unique(items) -> list:
    merged = []
    for item in items:
        if item not in merged:
            merged.append(item)
    return merged


def derive_time_range(sql: str | None, watermark: dict | None = None) -> str:
    """从最终 SQL 归纳时间范围；归纳不出来就明说未限定，不猜。"""

    sql = sql or ""
    has_snapshot = "snapshot_date_id" in sql

    date_ids: set[int] = {int(m) for m in _DATE_ID_RE.findall(sql)}
    for y, m, d in _ISO_DATE_RE.findall(sql):
        date_ids.add(int(f"{y}{m}{d}"))

    if date_ids:
        ordered = sorted(date_ids)
        lo, hi = ordered[0], ordered[-1]
        if has_snapshot and lo == hi:
            return f"快照日 {_fmt_date_id(lo)}"
        if lo == hi:
            return _fmt_date_id(lo)
        return f"{_fmt_date_id(lo)} ~ {_fmt_date_id(hi)}"

    if has_snapshot:
        facts = (watermark or {}).get("facts") or {}
        snapshots = []
        if "fact_inventory_balance" in sql:
            snapshots.append(facts.get("inventory_snapshot"))
        if "fact_receivable" in sql:
            snapshots.append(facts.get("receivable_snapshot"))
        snapshots.extend(
            [facts.get("inventory_snapshot"), facts.get("receivable_snapshot")]
        )
        snapshot = next((s for s in snapshots if s), None)
        if snapshot:
            return f"最新快照日 {snapshot}"

    years: list[str] = []
    years.extend(_YEAR_EQ_RE.findall(sql))
    for raw in _YEAR_IN_RE.findall(sql):
        years.extend(re.findall(r"20\d{2}", raw))
    for start, end in _YEAR_BETWEEN_RE.findall(sql):
        years.append(start if start == end else f"{start}–{end}")
    years = _merge_unique(sorted(years))

    quarters: list[str] = []
    for q in _QUARTER_EQ_RE.findall(sql):
        quarters.append(q.upper())
    for raw in _QUARTER_IN_RE.findall(sql):
        quarters.extend(_parse_q_list(raw))
    quarters = sorted(_merge_unique(quarters))

    months: list[int] = []
    month_span: tuple[int, int] | None = None
    for raw in _MONTH_EQ_RE.findall(sql):
        months.append(int(raw))
    for raw in _MONTH_IN_RE.findall(sql):
        months.extend(_parse_int_list(raw))
    for start, end in _MONTH_BETWEEN_RE.findall(sql):
        span = (int(start), int(end))
        if span[0] <= span[1]:
            month_span = span
            months.extend([span[0], span[1]])
        else:
            months.extend([int(start), int(end)])
    months = sorted({m for m in months if 1 <= m <= 12})

    parts: list[str] = []
    if years:
        parts.append("、".join(years) + " 年")
    if quarters:
        parts.append("、".join(quarters))
    elif month_span:
        parts.append(f"{month_span[0]}–{month_span[1]} 月")
    elif months:
        parts.append("、".join(str(m) for m in months) + " 月")
    if parts:
        return " ".join(parts)
    return "未限定时间范围"


def _currency_from_rows(result: list | None) -> list[str]:
    values: list[str] = []
    for row in result or []:
        if not isinstance(row, dict):
            continue
        for key, value in row.items():
            label = str(key).strip()
            if label.lower() in _CURRENCY_ROW_KEYS or "币种" in label:
                text = str(value).strip() if value is not None else ""
                if text and text not in values:
                    values.append(text)
    return values


def _currency_from_sql(sql: str | None) -> list[str]:
    sql = sql or ""
    values: list[str] = []
    for code in _SQL_CURRENCY_EQ_RE.findall(sql):
        values.append(code.upper())
    for raw in _SQL_CURRENCY_IN_RE.findall(sql):
        for code in _CURRENCY_CODE_RE.findall(raw):
            values.append(code.upper())
    return _merge_unique(values)


def _currency_from_descriptions(metas: list[dict]) -> str:
    descriptions = [m.get("description") or "" for m in metas]
    if any("分币种" in d for d in descriptions):
        return "按 CNY / USD 分币种"
    if any("7.2" in d and ("折算" in d or "汇率" in d) for d in descriptions):
        return "人民币（CNY，USD 按 7.2 折算）"
    if any("CNY" in d or "折人民币" in d for d in descriptions):
        return "人民币（CNY）"
    return "不涉及（非金额指标）"


def derive_currency(metas: list[dict], sql: str | None, result: list | None) -> str:
    row_values = _currency_from_rows(result)
    if row_values:
        if len(row_values) > 1:
            return "、".join(row_values) + "（分币种）"
        return row_values[0]
    sql_values = _currency_from_sql(sql)
    if sql_values:
        if len(sql_values) > 1:
            return "、".join(sql_values) + "（分币种）"
        return sql_values[0]
    return _currency_from_descriptions(metas)


def build_caliber(
    metric_names: list[str] | None,
    sql: str | None,
    result: list | None,
    watermark: dict | None,
) -> dict | None:
    """组装一条答复的口径说明；没有命中任何语义层指标时返回 None。"""

    definitions = _metric_definitions()
    metas: list[dict] = []
    seen: set[str] = set()
    for raw_name in metric_names or []:
        name = str(raw_name or "").strip()
        if not name or name in seen:
            continue
        meta = definitions.get(name)
        if meta is None:
            logger.warning("口径说明：语义层里找不到指标「{}」，已跳过", name)
            continue
        seen.add(name)
        metas.append(meta)
    if not metas:
        return None

    currency = derive_currency(metas, sql, result)
    time_range = derive_time_range(sql, watermark)
    watermark_text = (watermark or {}).get("text")

    metrics = [
        {
            "name": m["name"],
            "definition": m["definition"],
            "formula": m["formula"],
        }
        for m in metas
    ]
    metric_parts: list[str] = []
    for m in metrics:
        piece = f"{m['name']}——{m['definition']}" if m["definition"] else m["name"]
        if m["formula"]:
            piece += f"（公式：{m['formula']}）"
        metric_parts.append(piece)

    return {
        "metrics": metrics,
        "currency": currency,
        "time_range": time_range,
        "watermark": watermark_text,
        "text": (
            f"指标：{'；'.join(metric_parts)}｜币种：{currency}｜时间范围：{time_range}"
        ),
    }
