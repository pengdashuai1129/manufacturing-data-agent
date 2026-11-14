import yaml
from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import PromptTemplate
from langgraph.runtime import Runtime

from app.agent.context import DataAgentContext
from app.agent.llm import llm
from app.agent.nodes.validate_sql import deterministic_sql_error
from app.agent.sql_utils import extract_sql
from app.agent.state import DataAgentState
from app.core.logging import logger
from app.prompt.prompt_loader import load_prompt

MAX_CORRECTION_ATTEMPTS = 3

PROMPT_INPUT_VARIABLES = [
    "table_infos",
    "metric_infos",
    "date_info",
    "db_info",
    "query_hints",
    "query",
    "sql",
    "error",
]


class SQLCorrectionError(Exception):
    """纠错结果多次未通过语义 / 语法校验时抛出，不再把错 SQL 放行到执行。"""


async def _call_llm(values: dict) -> str:
    prompt = PromptTemplate(
        template=load_prompt("correct_sql"),
        input_variables=PROMPT_INPUT_VARIABLES,
    )
    chain = prompt | llm | StrOutputParser()
    return await chain.ainvoke(values)


async def correct_sql_with_retry(
    *,
    values: dict,
    sql: str,
    error: str,
    query: str,
    dw_mysql_repository,
    call_llm=_call_llm,
    max_attempts: int = MAX_CORRECTION_ATTEMPTS,
) -> str:
    """让 LLM 纠错，并用确定性守卫 + EXPLAIN 复检；不通过则带着新错误重试，全部失败则报错。"""

    current_sql = sql
    current_error = error

    for attempt in range(1, max_attempts + 1):
        payload = dict(values)
        payload["sql"] = current_sql
        payload["error"] = current_error

        result = await call_llm(payload)
        candidate = extract_sql(result)
        logger.info("第 {} 次修正后的 SQL：{}", attempt, candidate)

        check_error = deterministic_sql_error(query, candidate)
        if check_error is None:
            try:
                await dw_mysql_repository.validate(candidate)
            except Exception as e:
                check_error = str(e)

        if check_error is None:
            return candidate

        logger.warning(
            "第 {} 次修正结果未通过校验，丢弃并{}：{}",
            attempt,
            "重试" if attempt < max_attempts else "终止",
            check_error[:300],
        )
        current_sql = candidate
        current_error = (
            "上一次修正后的 SQL 仍未通过校验，错误如下；请基于这条 SQL 继续修正，"
            "并严格遵守语义层外键关系：\n" + check_error
        )

    raise SQLCorrectionError(
        f"SQL 自动修正 {max_attempts} 次后仍未通过语义 / 语法校验，已拒绝执行。最后一次错误：{current_error}"
    )


async def correct_sql(state: DataAgentState, runtime: Runtime[DataAgentContext]):

    writer = runtime.stream_writer
    writer("修正SQL")

    query = state["query"]
    table_infos = state["table_infos"]
    metric_infos = state["metric_infos"]
    date_info = state["date_info"]
    db_info = state["db_info"]
    query_hints = state.get("query_hints") or "（无）"
    sql = state["sql"]
    error = state["error"]
    dw_mysql_repository = runtime.context["dw_mysql_repository"]

    values = {
        "table_infos": yaml.dump(table_infos, allow_unicode=True, sort_keys=False),
        "metric_infos": yaml.dump(metric_infos, allow_unicode=True, sort_keys=False),
        "date_info": yaml.dump(date_info, allow_unicode=True, sort_keys=False),
        "db_info": yaml.dump(db_info, allow_unicode=True, sort_keys=False),
        "query_hints": query_hints,
        "query": query,
    }

    corrected = await correct_sql_with_retry(
        values=values,
        sql=sql,
        error=error,
        query=query,
        dw_mysql_repository=dw_mysql_repository,
    )
    return {"sql": corrected}
