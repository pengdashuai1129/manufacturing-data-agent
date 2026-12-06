"""复合问题拆分：把一句话里的多个子问拆成独立子问，逐个走问数流水线。

判定偏保守，只拆「明显是多问」的题：
- 按 ？/?/。/；/换行 或 逗号顿号 分隔后，每一段都带疑问 / 统计线索；
- 排除反问 / 口径说明尾巴（「能不能把两者加起来当成…」）与代词开头（「他今年…」）；
- 后半句须自带业务对象词（车间 / 不良 / 缺料 / 回款…），避免把「原因是 A？各多少条？」
  这类连续追问拆散；
- 首段有明确时间前缀而后段没写时间时，自动继承时间前缀；后段缺指标时从首段继承指标词。
非复合问题原样返回 `[query]`，不影响原有单问链路。
"""

from functools import lru_cache
import re

from app.agent.semantic_layer import load_meta_config

MAX_SEGMENTS = 4

_CUE_RE = re.compile(
    r"多少|几(?:个|张|单|件|笔|台|份|种|条|家|位|次)?|哪些|哪个|哪家|哪一|哪里|哪种|哪类|"
    r"谁|什么|如何|怎么|怎么样|是否|有没有|排名|最高|最低|最多|最少|占比|分布|分别|各"
)
_INTERROGATIVE_START_RE = re.compile(
    r"^(?:那|那么)?(?:哪|谁|什么|多少|几|如何|怎么|是否|有没有|排名|最高|最低|最多|最少|分别|各)"
)
_CONTINUATION_START_RE = re.compile(r"^(?:分别|各|其中|主要|具体|大概|大约|约|以及|还有|并且)")
_PRONOUN_START_RE = re.compile(r"^(?:他|她|它|其|该|这|那[个些种家]|前者|后者)")
_META_TAIL_RE = re.compile(r"能不能|能否|可不可以|是否可以把?|可以.{0,12}吗|加起来|相加|当成|视为|算不算")

_DOMAIN_WORDS = (
    "车间", "不良", "缺料", "齐套", "回款", "应收", "账龄", "库存", "采购", "供应商",
    "合同", "客户", "业务员", "产品", "物料", "产量", "加工量", "毛利", "成本",
    "报价", "样品", "账龄", "仓库", "工序", "交付", "中标", "延期", "产量", "工单",
    "安全库存", "在途", "到货",
)

_LEADING_TIME_RE = re.compile(
    r"^(?:截至\s*[^，,。？?]{1,20}"
    r"|20\d{2}\s*年(?:\s*(?:上半年|下半年|全年|\d{1,2}\s*[-~到至]\s*\d{1,2}\s*月))?"
    r"|今年上半年|今年下半年|今年以来|今年至今|今年|去年|上个月|上季度|本季度|这个月|本月|上半年|下半年)\s*"
)
_HAS_TIME_RE = re.compile(
    r"20\d{2}|年|季度|上半年|下半年|今年|去年|截至|今年以来|至今|本月|这个月|本季度|上个月|上月|\d{1,2}\s*月"
)


@lru_cache(maxsize=1)
def _metric_terms() -> tuple[str, ...]:
    config = load_meta_config()
    terms: set[str] = set()
    for metric in config.metrics or []:
        if metric.name:
            terms.add(metric.name)
        for alias in metric.alias or []:
            if alias and len(alias) >= 2:
                terms.add(alias)
    return tuple(sorted((t for t in terms if len(t) >= 2), key=len, reverse=True))


def _find_metric(text: str) -> str | None:
    for term in _metric_terms():
        if term in text:
            return term
    return None


def _has_domain_word(text: str) -> bool:
    return any(word in text for word in _DOMAIN_WORDS)


def _clean(piece: str) -> str:
    return piece.strip(" \t\r\n，,、；;。？?")


def _can_split_by_comma(left: str, right: str) -> bool:
    left = left.strip()
    right = right.strip()
    if not left or not right:
        return False
    if not _CUE_RE.search(left):
        return False
    if _CONTINUATION_START_RE.match(right):
        return False
    if not _INTERROGATIVE_START_RE.match(right):
        return False
    if not _CUE_RE.search(right):
        return False
    if _PRONOUN_START_RE.match(right):
        return False
    return _has_domain_word(right)


def _split_by_comma(text: str) -> list[str]:
    tokens = re.split(r"([，,、])", text)
    if len(tokens) < 3:
        return [text]
    segments: list[str] = []
    current = tokens[0]
    for i in range(1, len(tokens), 2):
        sep = tokens[i]
        nxt = tokens[i + 1]
        if _can_split_by_comma(current, nxt):
            segments.append(current)
            current = nxt
        else:
            current = current + sep + nxt
    segments.append(current)
    return [_clean(s) for s in segments if _clean(s)]


def _split_raw(text: str) -> list[str]:
    hard_pieces = [_clean(p) for p in re.split(r"[\n\r；;。？?]+", text)]
    hard_pieces = [p for p in hard_pieces if p]
    if len(hard_pieces) >= 2:
        pieces: list[str] = []
        for p in hard_pieces:
            pieces.extend(_split_by_comma(p))
        return pieces
    return _split_by_comma(text)


_SUPERLATIVE_RE = re.compile(
    r"^(?P<t>(?:20\d{2}\s*年\s*|今年|去年|上半年|下半年)*)"
    r"(?P<head>哪[个家种些类]?.{0,12}?)"
    r"(?P<sup>最高|最低|最多|最少|最大|最小|第一)"
)


def _inherit_metric(right: str, left: str) -> str:
    if _find_metric(right):
        return right
    metric = _find_metric(left)
    if not metric:
        return right
    # 只对「哪个车间最高」这类最高级追问补指标，普通「多少张」子问保持原样
    match = _SUPERLATIVE_RE.match(right)
    if match and "的" not in match.group("head"):
        return (
            f"{match.group('t')}{match.group('head')}的{metric}"
            f"{right[match.end('head'):]}"
        )
    return right


def decompose_query(query: str) -> list[str]:
    """返回子问列表；不是复合问题时返回 `[query]`（原样，不加标点）。"""

    text = (query or "").strip()
    if not text:
        return []

    pieces = _split_raw(text)
    pieces = [p for p in pieces if p]
    if len(pieces) < 2:
        return [text]

    # 反问 / 口径说明尾巴（如 M09「能不能把两者加起来当成公司总产出？」）不拆
    if any(_META_TAIL_RE.search(p) for p in pieces):
        return [text]
    # 代词开头的后续问依赖上一问答案，不拆
    if any(_PRONOUN_START_RE.match(p) for p in pieces[1:]):
        return [text]
    # 每段都要是像样的问句（有统计 / 疑问线索）
    if any(not _CUE_RE.search(p) for p in pieces):
        return [text]
    # 后续子问须自带业务对象词，避免「哪种原因最多」这类指代被拆散
    for p in pieces[1:]:
        if not _has_domain_word(p):
            return [text]

    prefix = ""
    lead = _LEADING_TIME_RE.match(pieces[0])
    if lead:
        prefix = lead.group(0).strip()

    sub_questions: list[str] = []
    for idx, piece in enumerate(pieces):
        if idx > 0:
            if prefix and not _HAS_TIME_RE.search(piece):
                piece = prefix + piece
            piece = _inherit_metric(piece, pieces[0])
        if not piece.endswith(("？", "?")):
            piece += "？"
        sub_questions.append(piece)

    sub_questions = sub_questions[:MAX_SEGMENTS]
    if len(sub_questions) < 2:
        return [text]
    return sub_questions
