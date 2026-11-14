"""员工别名 / 相对时间 / 模糊动词指代的确定性解析。

这些解析不交给 LLM 自由发挥：
- 员工别名（老A、小B、C哥…）→ 员工编号，权限在这里先做硬校验（别名不绕过权限）；
- 上个月 / 上季度 / 今年以来 → 按评测日锁定具体日期区间，写入 query_hints 指导 SQL；
- 「做了多少」这类口径不明的模糊动词 → 不拍口径，直接反问澄清并给出候选。
"""

from dataclasses import dataclass
from datetime import date
import calendar
import re

from app.entities.user import ROLE_SALESMAN, User
from app.services.row_policy import RowPolicyDenied


@dataclass(frozen=True)
class EmployeeMention:
    token: str
    employee_id: str
    employee_name: str
    department: str
    employee_role: str
    matched_by: str  # "name" | "alias"


@dataclass(frozen=True)
class RelativeTime:
    phrase: str
    kind: str  # "month" | "quarter" | "ytd"
    start: date
    end: date
    label: str


def _split_aliases(raw) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, (list, tuple, set)):
        parts = list(raw)
    else:
        parts = re.split(r"[,，、;；/\s]+", str(raw))
    return [str(p).strip() for p in parts if str(p).strip()]


def resolve_employee_mentions(query: str, employees: list[dict]) -> list[EmployeeMention]:
    """在问题里找员工全名或别名（别名在 dim_employee.alias，逗号分隔）。"""

    query = query or ""
    candidates: list[tuple[str, dict, str]] = []
    for emp in employees or []:
        employee_id = str(emp.get("employee_id") or "").strip()
        name = str(emp.get("employee_name") or "").strip()
        if not employee_id or not name:
            continue
        if name in query:
            candidates.append((name, emp, "name"))
        for alias in _split_aliases(emp.get("alias")):
            if len(alias) >= 2 and alias in query and alias != name:
                candidates.append((alias, emp, "alias"))

    # 长词优先，避免「陈晓」里的「晓晓」、「小B」里的单字之类重复命中
    candidates.sort(key=lambda item: len(item[0]), reverse=True)

    mentions: list[EmployeeMention] = []
    seen_ids: set[str] = set()
    accepted_tokens: list[str] = []
    for token, emp, matched_by in candidates:
        employee_id = str(emp["employee_id"]).strip()
        if employee_id in seen_ids:
            continue
        if any(token in existing for existing in accepted_tokens):
            continue
        seen_ids.add(employee_id)
        accepted_tokens.append(token)
        mentions.append(
            EmployeeMention(
                token=token,
                employee_id=employee_id,
                employee_name=str(emp.get("employee_name") or ""),
                department=str(emp.get("department") or ""),
                employee_role=str(emp.get("employee_role") or ""),
                matched_by=matched_by,
            )
        )
    return mentions


def check_mention_permission(user: User, mentions: list[EmployeeMention], employees: list[dict]) -> None:
    """别名 / 姓名指代先做权限校验，越权直接拒绝（不依赖下游 SQL 是否 SELECT 员工列）。"""

    if not mentions or user is None or not getattr(user, "is_restricted", False):
        return

    if user.role == ROLE_SALESMAN:
        for mention in mentions:
            if mention.employee_id != user.employee_id:
                who = f"「{mention.token}」({mention.employee_name})"
                raise RowPolicyDenied(
                    f"该问题涉及其他员工{who}的数据，当前角色只能查看自己名下的单据。"
                    "可以改成问自己的情况，比如「我上季度的合同额是多少」"
                )
        return

    if getattr(user, "scope_by_department", False):
        me = next(
            (e for e in employees or [] if str(e.get("employee_id") or "") == str(user.employee_id)),
            None,
        )
        my_department = str(me.get("department") or "") if me else ""
        allowed_departments = {d for d in (my_department, *getattr(user, "scope_departments", ())) if d}
        allowed_text = "、".join(sorted(allowed_departments)) or "未知"
        for mention in mentions:
            if mention.employee_id == user.employee_id:
                continue
            if not mention.department or mention.department not in allowed_departments:
                raise RowPolicyDenied(
                    f"该问题涉及其他部门员工「{mention.token}」({mention.employee_name}，"
                    f"{mention.department or '未知部门'})的数据，当前角色只能查看归属部门"
                    f"（{allowed_text}）的业务记录"
                )
        return

    for mention in mentions:
        if mention.employee_id != user.employee_id:
            raise RowPolicyDenied(
                f"该问题涉及其他员工「{mention.token}」({mention.employee_name})的数据，当前角色无权查看"
            )


def resolve_relative_time(query: str, today: date | None = None) -> RelativeTime | None:
    """按评测日锁定 上个月 / 上季度 / 今年以来 的日期区间。"""

    query = query or ""
    today = today or date.today()

    month_match = re.search(r"上个月|上一个月|上月", query)
    if month_match:
        if today.month > 1:
            year, month = today.year, today.month - 1
        else:
            year, month = today.year - 1, 12
        last_day = calendar.monthrange(year, month)[1]
        return RelativeTime(
            phrase=month_match.group(0),
            kind="month",
            start=date(year, month, 1),
            end=date(year, month, last_day),
            label=f"{year} 年 {month} 月",
        )

    quarter_match = re.search(r"上季度|上一个季度|上一季度", query)
    if quarter_match:
        current_quarter = (today.month - 1) // 3 + 1
        if current_quarter == 1:
            year, quarter = today.year - 1, 4
        else:
            year, quarter = today.year, current_quarter - 1
        start_month = (quarter - 1) * 3 + 1
        end_month = start_month + 2
        return RelativeTime(
            phrase=quarter_match.group(0),
            kind="quarter",
            start=date(year, start_month, 1),
            end=date(year, end_month, calendar.monthrange(year, end_month)[1]),
            label=f"{year} 年第{quarter}季度（Q{quarter}）",
        )

    ytd_match = re.search(r"今年以来|今年至今|年初至今|今年到目前为止|今年到现在|今年迄今", query)
    if ytd_match:
        return RelativeTime(
            phrase=ytd_match.group(0),
            kind="ytd",
            start=date(today.year, 1, 1),
            end=today,
            label=f"{today.year} 年 1 月 1 日至 {today.isoformat()}",
        )

    return None


def relative_time_hint(rel: RelativeTime, today: date | None = None) -> str:
    today = today or date.today()
    start_id = rel.start.strftime("%Y%m%d")
    end_id = rel.end.strftime("%Y%m%d")
    if rel.kind == "month":
        date_filter = f"dim_date: year = {rel.start.year} AND month = {rel.start.month}"
    elif rel.kind == "quarter":
        quarter = (rel.start.month - 1) // 3 + 1
        date_filter = f"dim_date: year = {rel.start.year} AND quarter = 'Q{quarter}'"
    else:
        date_filter = f"dim_date: year = {rel.start.year}"
    hint = (
        f"时间锁定：「{rel.phrase}」按今天（{today.isoformat()}）锁定为 {rel.label}"
        f"（{rel.start.isoformat()} ~ {rel.end.isoformat()}；日期外键 BETWEEN {start_id} AND {end_id}；"
        f"{date_filter}）。不得按其它年份 / 月份 / 季度统计。"
    )
    if rel.kind == "ytd":
        hint += "注意：采购/库存/齐套/回款/应收/成本毛利等新增表只覆盖 2026 年上半年，若问题属于这些主题则截止 20260630。"
    return hint


def employee_hint(mention: EmployeeMention) -> str:
    return (
        f"人员指代：「{mention.token}」指 {mention.employee_name}"
        f"（员工编号 {mention.employee_id}，{mention.department}，{mention.employee_role}）。"
        f"统计该员工的数据时直接用 employee_id = '{mention.employee_id}' 等值过滤；"
        "不要在 SELECT / GROUP BY 中输出员工姓名或员工编号列，也不要按姓名做 LIKE 模糊匹配。"
    )


_SELF_REFERENCE_RE = re.compile(r"我|本人|自己")


def is_self_reference_query(query: str) -> bool:
    return bool(_SELF_REFERENCE_RE.search(query or ""))


def build_self_hint(user: User, employees: list[dict] | None = None) -> str | None:
    """第一人称（我 / 本人 / 自己 / 名下）指向当前登录员工，避免 LLM 猜成其他 employee_id。"""

    if user is None or not getattr(user, "employee_id", None):
        return None
    employee = next(
        (e for e in employees or [] if str(e.get("employee_id") or "") == str(user.employee_id)),
        None,
    )
    label = (
        f"{employee.get('employee_name')}（{employee.get('department')}）" if employee else "当前登录员工"
    )
    return (
        f"第一人称指代：问题里的「我 / 我的 / 本人 / 自己 / 名下」指当前登录员工 {user.employee_id} {label}。"
        f"统计时直接用 employee_id = '{user.employee_id}' 等值过滤（事实表有 employee_id 列时直接过滤，"
        "否则按语义层外键 JOIN fact_order / dim_employee 取 employee_id）；"
        "不要引用其他员工编号，也不要在 SELECT / GROUP BY 中输出员工姓名或员工编号列。"
    )


def build_query_hints(
    mentions: list[EmployeeMention],
    rel: RelativeTime | None,
    today: date | None = None,
    self_hint: str | None = None,
) -> str:
    hints = [employee_hint(m) for m in mentions]
    if not hints and self_hint:
        hints.append(self_hint)
    if rel is not None:
        hints.append(relative_time_hint(rel, today))
    return "\n".join(hints)


def build_alias_keywords(mentions: list[EmployeeMention]) -> list[str]:
    keywords: list[str] = []
    for mention in mentions:
        for word in (
            mention.employee_name,
            mention.employee_id,
            "员工姓名",
            "员工编号",
            "员工别名",
            "昵称",
            "业务员",
        ):
            if word and word not in keywords:
                keywords.append(word)
    return keywords


# 「做了多少 / 干了多少 / 做了几单」这类模糊动词，没带指标口径时需要澄清
_VAGUE_ACTION_RE = re.compile(r"(?:做|干|弄|搞)(?:了|得|的)?(?:多少|几(?:个|单|份|张|件|笔)?)")
# 已经明确指标口径的说法（含数量词），不拦截
_EXPLICIT_METRIC_RE = re.compile(
    r"合同|订单|报价|中标|落标|样品|回款|收款|应收|账龄|毛利|成本|利润|产量|产能|车间|不良|缺陷|"
    r"库存|采购|供应商|物料|缺料|齐套|金额|数量|多少份|多少张|多少件|多少单|多少笔|多少台|"
    r"几份|几张|几件|几单|几笔|几台|业绩",
    re.IGNORECASE,
)


def is_vague_action_query(query: str) -> bool:
    query = query or ""
    if not _VAGUE_ACTION_RE.search(query):
        return False
    return _EXPLICIT_METRIC_RE.search(query) is None


def build_vague_action_clarify(
    mentions: list[EmployeeMention],
    rel: RelativeTime | None,
    today: date | None = None,
) -> str:
    today = today or date.today()
    prefix_parts: list[str] = []
    if rel is not None:
        prefix_parts.append(
            f"按今天（{today.isoformat()}），「{rel.phrase}」指 {rel.label}"
            f"（{rel.start.isoformat()} ~ {rel.end.isoformat()}）"
        )
    if mentions:
        mention = mentions[0]
        prefix_parts.append(
            f"「{mention.token}」对应 {mention.employee_name}（{mention.employee_id}，{mention.department}）"
        )
    prefix = ("；".join(prefix_parts) + "。") if prefix_parts else ""
    example = "老A上季度合同额多少" if mentions else "上季度合同额多少"
    return (
        prefix
        + "「做了多少」口径不明确，我不替您拍口径，请确认想看哪一项："
        "①合同额（合同金额，按 CNY / USD 分币种列出）；②回款金额（分币种）；③合同 / 订单数。"
        f"确认后我直接出数（例如「{example}」）。"
    )
