
from typing import TypedDict

from app.entities.column_info import ColumnInfo
from app.entities.metric_info import MetricInfo
from app.entities.value_info import ValueInfo


class ColumnInfoState(TypedDict):

    name: str
    type: str
    role: str
    examples: list
    description: str
    alias: list[str]
 


class TableInfoState(TypedDict):

    name: str
    role: str
    description: str
    columns: list[ColumnInfoState]


class MetricInfoState(TypedDict):

    name: str
    description: str
    relevant_columns: list[str]
    alias: list[str]


class DateInfoState(TypedDict):

    date: str
    weekday: str
    quarter: str


class DBInfoState(TypedDict):

    dialect: str
    version: str


class DataAgentState(TypedDict):

    query: str

    keywords: list[str]

    retrieved_column_infos: list[ColumnInfo]

    # 字段 id → RRF 融合分。单独放一个键，是为了不把分数塞进 table_infos ——
    # 那份结构会被 yaml.dump 进 LLM 提示词，多一个字段就是多一份噪声。
    # 重排节点靠它把「多路召回的共识」和「词面重合度」混起来。
    recall_scores: dict[str, float]

    retrieved_value_infos: list[ValueInfo]

    retrieved_metric_infos: list[MetricInfo]

    table_infos: list[TableInfoState]

    metric_infos: list[MetricInfoState]

    rerank_note: str | None

    date_info: DateInfoState

    db_info: DBInfoState

    # 前置守卫（scope_gate）的直接回答：clarify=需要澄清，no_data=无该数据。
    # 非空时图直接结束，不进入 SQL 生成流水线。
    answer_type: str | None

    answer: str | None

    # 指代消解提示：员工别名 → employee_id、相对时间 → 具体日期区间。
    # 注入 generate_sql / correct_sql 的提示词，不改变答案本身。
    query_hints: str | None

    # 别名展开后的召回关键词（员工姓名 / 编号等），让 Schema Linking 能命中 dim_employee.
    alias_keywords: list[str] | None

    # 召回消融开关（默认 None 视为开启）：关闭取值 ES 召回 / 关闭向量召回（字段 + 指标）。
    # 仅离线评测脚本使用，线上请求不传。
    enable_value_recall: bool | None

    enable_vector_recall: bool | None

    sql: str

    row_policy_note: str | None

    error: str | None

    result: list[dict]
