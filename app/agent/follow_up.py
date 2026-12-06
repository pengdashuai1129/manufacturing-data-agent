"""多轮追问解析：把省略了时间 / 对象 / 指标的追问改写成可独立查询的完整问题。

只基于历史用户问题文本做确定性改写（不依赖上一轮答案内容），典型场景：
- 时间省略 / 替换：「今年合同额是多少？」→「那上个月呢」⇒「上个月合同额是多少？」
- 对象省略 / 替换：「今年各业务员的合同额是多少？」→「那回款呢」⇒「今年各业务员的回款是多少？」
- 两者同时替换：「那上个月的回款呢」⇒「上个月的合同额…」中的时间与指标一起替换
- 人员替换：上一问含员工姓名 / 别名，追问只给新姓名 / 别名时替换之

只认「短追问」句式（那…呢 / 那…的 / 只给时间或对象），完整独立问题一律不改写，
避免误伤正常问法；解析失败返回 None，调用方按普通问题处理。
"""

from dataclasses import dataclass
import re

from app.agent.references import resolve_employee_mentions

# 相对 / 绝对时间短语（长词在前，避免「今年」抢先匹配「今年上半年」）
TIME_PHRASES: tuple[str, ...] = (
    "2026年上半年",
    "2025年上半年",
    "2026年下半年",
    "2025年下半年",
    "今年以来",
    "今年上半年",
    "今年下半年",
    "今年至今",
    "上个月",
    "上季度",
    "这个月",
    "本季度",
    "2026年",
    "2025年",
    "2024年",
    "去年",
    "今年",
    "上半年",
    "下半年",
    "本月",
    "上月",
)

# 可被追问替换的业务对象 / 指标短词（长词在前）
OBJECT_PHRASES: tuple[str, ...] = (
    "合同金额",
    "合同数量",
    "合同额",
    "合同数",
    "合同",
    "回款金额",
    "回款率",
    "回款",
    "中标率",
    "报价金额",
    "样品单数",
    "样品转化率",
    "毛利率",
    "毛利",
    "销售成本",
    "成本",
    "采购金额",
    "采购在途金额",
    "采购到货及时率",
    "到货及时率",
    "采购",
    "库存周转率",
    "库存金额",
    "库存",
    "应收账款余额",
    "逾期应收金额",
    "逾期应收",
    "应收",
    "产能达成率",
    "产量",
    "车间加工量",
    "加工量",
    "车间工序达成率",
    "不良率",
    "不良",
    "工单齐套率",
    "齐套率",
    "缺料金额",
    "缺料",
    "合同交付及时率",
    "交付及时率",
    "平均延期天数",
    "延期天数",
)


def _alt(words: tuple[str, ...]) -> str:
    return "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))


_TIME_ALT = _alt(TIME_PHRASES)
_OBJECT_ALT = _alt(OBJECT_PHRASES)

_LEAD = r"(?:那|那么|换成|改成|如果是)?\s*"
_TAIL = r"(?:的)?(?:呢|怎么样|如何|是多少|多少)?\s*[？?]?$"

_COMBO_RE = re.compile(
    rf"^{_LEAD}(?P<t>{_TIME_ALT})\s*的?\s*(?P<o>{_OBJECT_ALT}){_TAIL}"
)
_TIME_ONLY_RE = re.compile(rf"^{_LEAD}(?P<t>{_TIME_ALT}){_TAIL}")
_OBJECT_ONLY_RE = re.compile(rf"^{_LEAD}(?P<o>{_OBJECT_ALT}){_TAIL}")

# 上一问里的时间表达（第一个命中即替换）
_PREV_TIME_RE = re.compile(
    r"截至\s*[^，,。？?]{1,20}"
    r"|20\d{2}\s*年(?:\s*(?:上半年|下半年|全年|\d{1,2}\s*[-~到至]\s*\d{1,2}\s*月))?"
    r"|今年以来|今年上半年|今年下半年|今年至今"
    r"|上个月|上月|上季度|这个月|本季度|本月|今年|去年|上半年|下半年"
)

_METRIC_ALT = _alt(OBJECT_PHRASES)
_PREV_OBJECT_RE = re.compile(_METRIC_ALT)

# 追问里新给的对象词 → 用来替换上一问的规范说法
_CANONICAL_OBJECT = {
    "合同": "合同额",
    "合同数": "合同数",
    "合同额": "合同额",
    "合同金额": "合同金额",
    "回款": "回款",
    "采购": "采购",
    "库存": "库存",
    "应收": "应收",
    "产量": "产量",
    "毛利": "毛利",
}


@dataclass(frozen=True)
class FollowUpResult:
    resolved_query: str
    note: str
    prev_question: str


def _canonical(obj: str) -> str:
    return _CANONICAL_OBJECT.get(obj, obj)


def _replace_time(prev: str, new_time: str) -> str:
    if _PREV_TIME_RE.search(prev):
        return _PREV_TIME_RE.sub(new_time, prev, count=1)
    return f"{new_time}{prev}"


def _replace_object(prev: str, new_obj: str) -> str | None:
    match = _PREV_OBJECT_RE.search(prev)
    if not match:
        return None
    return prev[: match.start()] + _canonical(new_obj) + prev[match.end() :]


def _employee_tokens(employees: list[dict] | None) -> list[str]:
    tokens: list[str] = []
    for emp in employees or []:
        name = str(emp.get("employee_name") or "").strip()
        if name:
            tokens.append(name)
        raw_alias = emp.get("alias")
        if raw_alias:
            for part in re.split(r"[,，、;；/\s]+", str(raw_alias)):
                part = part.strip()
                if len(part) >= 2 and part not in tokens:
                    tokens.append(part)
    return sorted(set(tokens), key=len, reverse=True)


def _resolve_employee_switch(
    follow: str, prev: str, employees: list[dict] | None
) -> str | None:
    tokens = _employee_tokens(employees)
    if not tokens:
        return None
    token_alt = _alt(tuple(tokens))
    pattern = re.compile(rf"^{_LEAD}(?P<who>{token_alt})(?:的)?(?:呢|的)?\s*[？?]?$")
    match = pattern.match(follow)
    if not match:
        return None
    new_token = match.group("who")
    mentions = resolve_employee_mentions(prev, employees or [])
    if not mentions:
        return None
    old_token = mentions[0].token
    if old_token not in prev:
        return None
    return prev.replace(old_token, new_token, 1)


def _resolve_one(
    follow: str, prev: str | None, employees: list[dict] | None
) -> str | None:
    if not follow or not prev:
        return None

    combo = _COMBO_RE.match(follow)
    if combo:
        resolved = _replace_object(prev, combo.group("o"))
        if resolved is None:
            return None
        return _replace_time(resolved, combo.group("t"))

    time_match = _TIME_ONLY_RE.match(follow)
    if time_match:
        return _replace_time(prev, time_match.group("t"))

    object_match = _OBJECT_ONLY_RE.match(follow)
    if object_match:
        return _replace_object(prev, object_match.group("o"))

    return _resolve_employee_switch(follow, prev, employees)


def _short(text: str, limit: int = 30) -> str:
    return text if len(text) <= limit else text[:limit] + "…"


def resolve_follow_up(
    query: str,
    history: list[str] | None,
    employees: list[dict] | None = None,
) -> FollowUpResult | None:
    """把追问结合历史改写成独立问题；不是追问或无法可靠改写时返回 None。"""

    if not query or not query.strip() or not history:
        return None

    recent = [h.strip() for h in history if isinstance(h, str) and h.strip()][-4:]
    if not recent:
        return None

    # 历史里如果也有追问，先逐轮折叠成完整问题，保证链式追问可用
    effective: list[str] = []
    for item in recent:
        resolved = _resolve_one(item, effective[-1] if effective else None, employees)
        effective.append(resolved or item)
    prev = effective[-1]

    follow = query.strip()
    resolved = _resolve_one(follow, prev, employees)
    if not resolved or resolved == follow:
        return None
    return FollowUpResult(
        resolved_query=resolved,
        note=f"已结合上一问「{_short(prev)}」理解为：{resolved}",
        prev_question=prev,
    )
