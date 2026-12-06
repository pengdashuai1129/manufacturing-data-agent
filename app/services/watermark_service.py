"""数据水位：从数仓事实表的真实日期推导覆盖窗口，不写死日期。

facts 由 DWMySQLRepository.get_date_coverage() 返回，形如：
    {"order_date": {"min": 20250101, "max": 20261008}, ...}

销售 / 生产基础表的窗口取 6 个业务日期列的 min / max；
新增 10 张表的窗口取交易 / 快照日期（排除计划、承诺、到期这类未来日期）的 min / max；
合同数据截止日单独取 fact_order.order_date 的 max。
"""

import time
from datetime import datetime

from app.core.logging import logger

WATERMARK_TTL_SECONDS = 300

# 销售 / 生产基础表的日期列（只用实际发生日期；plan_done_date 是计划日期，会超出实际覆盖）
BASE_KEYS = (
    "order_date",
    "quote_date",
    "sample_date",
    "actual_done_date",
    "process_done_date",
)

# 新增 10 张表的窗口日期列（只用实际发生 / 快照日期，不用承诺日、到期日）
EXTENDED_KEYS = (
    "purchase_order_date",
    "purchase_arrival_date",
    "material_required_date",
    "inventory_flow_date",
    "inventory_snapshot_date",
    "receipt_date",
    "receivable_snapshot_date",
)

_cache: dict = {"value": None, "expires_at": 0.0}


def invalidate_watermark_cache() -> None:
    _cache["value"] = None
    _cache["expires_at"] = 0.0


def _to_int(value) -> int | None:
    if value is None:
        return None
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def _fmt_date_id(value) -> str | None:
    n = _to_int(value)
    if n is None or len(str(n)) != 8:
        return None
    s = str(n)
    return f"{s[0:4]}-{s[4:6]}-{s[6:8]}"


def _span(facts: dict, keys: tuple[str, ...]) -> tuple[str | None, str | None]:
    mins, maxs = [], []
    for key in keys:
        item = facts.get(key) or {}
        lo = _to_int(item.get("min"))
        hi = _to_int(item.get("max"))
        if lo is not None:
            mins.append(lo)
        if hi is not None:
            maxs.append(hi)
    start = _fmt_date_id(min(mins)) if mins else None
    end = _fmt_date_id(max(maxs)) if maxs else None
    return start, end


def _max_of(facts: dict, key: str) -> str | None:
    item = facts.get(key) or {}
    return _fmt_date_id(_to_int(item.get("max")))


def build_watermark(facts: dict) -> dict:
    """把日期覆盖事实汇总成一句话 + 结构化字段。"""

    base_start, base_end = _span(facts, BASE_KEYS)
    ext_start, ext_end = _span(facts, EXTENDED_KEYS)
    contract_cutoff = _max_of(facts, "order_date")
    inventory_snapshot = _max_of(facts, "inventory_snapshot_date")
    receivable_snapshot = _max_of(facts, "receivable_snapshot_date")

    parts = []
    if base_start or base_end:
        base_text = f"销售/生产基础表 {base_start or '?'} ~ {base_end or '?'}"
        if contract_cutoff:
            base_text += f"（合同下单数据截至 {contract_cutoff}）"
        parts.append(base_text)
    if ext_start or ext_end:
        parts.append(f"采购/库存/齐套/回款/应收/成本毛利 {ext_start or '?'} ~ {ext_end or '?'}")
    snapshot_bits = []
    if inventory_snapshot:
        snapshot_bits.append(f"库存快照 {inventory_snapshot}")
    if receivable_snapshot:
        snapshot_bits.append(f"应收快照 {receivable_snapshot}")
    text = "数据水位：" + "；".join(parts)
    if snapshot_bits:
        text += "（" + "、".join(snapshot_bits) + "）"
    text += "。"

    return {
        "text": text,
        "facts": {
            "base_start": base_start,
            "base_end": base_end,
            "contract_cutoff": contract_cutoff,
            "extended_start": ext_start,
            "extended_end": ext_end,
            "inventory_snapshot": inventory_snapshot,
            "receivable_snapshot": receivable_snapshot,
            "raw": facts,
        },
        "computed_at": datetime.now().isoformat(timespec="seconds"),
    }


async def get_watermark(dw_mysql_repository) -> dict | None:
    """带 TTL 缓存的水位读取；数据库异常时返回 None，不影响问数主流程。"""

    now = time.monotonic()
    if _cache["value"] is not None and now < _cache["expires_at"]:
        return _cache["value"]
    try:
        facts = await dw_mysql_repository.get_date_coverage()
    except Exception as e:
        logger.warning("读取数据水位失败，本次不展示水位：{}: {}", type(e).__name__, e)
        return None
    value = build_watermark(facts)
    _cache["value"] = value
    _cache["expires_at"] = now + WATERMARK_TTL_SECONDS
    return value
