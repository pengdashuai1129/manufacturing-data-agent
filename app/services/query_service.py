
import json
import time
from datetime import datetime

from langchain_ollama import OllamaEmbeddings

from app.agent.context import DataAgentContext
from app.agent.follow_up import resolve_follow_up
from app.agent.graph import graph
from app.agent.query_decompose import decompose_query
from app.agent.state import DataAgentState
from app.clients.rerank_client import RerankClient
from app.core.context import request_id_ctx_var
from app.core.logging import logger
from app.entities.user import User
from app.repositories.es.value_es_repository import ValueESRepository
from app.repositories.mysql.app.app_mysql_repository import AppMySQLRepository
from app.repositories.mysql.dw.dw_mysql_repository import DWMySQLRepository
from app.repositories.mysql.meta.meta_mysql_repository import MetaMySQLRepository
from app.repositories.qdrant.column_qdrant_repository import ColumnQdrantRepository
from app.repositories.qdrant.metric_qdrant_repository import MetricQdrantRepository
from app.services.caliber_service import build_caliber
from app.services.row_policy import RowPolicyDenied
from app.services.watermark_service import get_watermark

NODE_LABELS = {
    "scope_gate": "判断问题口径",
    "extract_keywords": "抽取关键词",
    "recall_column": "召回字段",
    "recall_value": "召回取值",
    "recall_metric": "召回指标",
    "merge_retrieved_info": "合并召回信息",
    "rerank_retrieved_info": "重排候选",
    "filter_table": "过滤表结构",
    "filter_metric": "过滤指标",
    "add_extra_context": "补充上下文",
    "generate_sql": "生成SQL",
    "validate_sql": "校验SQL",
    "correct_sql": "修正SQL",
    "apply_row_policy": "应用数据权限",
    "run_sql": "执行查询",
}


def _to_sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"


def _json_snapshot(value):
    if value is None:
        return None
    return json.loads(json.dumps(value, default=str))


class QueryService:

    def __init__(
        self,
        meta_mysql_repository: MetaMySQLRepository,
        embedding_client: OllamaEmbeddings,
        dw_mysql_repository: DWMySQLRepository,
        column_qdrant_repository: ColumnQdrantRepository,
        metric_qdrant_repository: MetricQdrantRepository,
        value_es_repository: ValueESRepository,
        app_mysql_repository: AppMySQLRepository,
        rerank_client: RerankClient,
    ):
        self.meta_mysql_repository = meta_mysql_repository
        self.dw_mysql_repository = dw_mysql_repository
        self.embedding_client = embedding_client
        self.column_qdrant_repository = column_qdrant_repository
        self.metric_qdrant_repository = metric_qdrant_repository
        self.value_es_repository = value_es_repository
        self.app_mysql_repository = app_mysql_repository
        self.rerank_client = rerank_client

    async def query(self, query: str, user: User, history: list[str] | None = None):

        context = DataAgentContext(
            column_qdrant_repository=self.column_qdrant_repository,
            metric_qdrant_repository=self.metric_qdrant_repository,
            value_es_repository=self.value_es_repository,
            embedding_client=self.embedding_client,
            meta_mysql_repository=self.meta_mysql_repository,
            dw_mysql_repository=self.dw_mysql_repository,
            rerank_client=self.rerank_client,
            user=user,
        )

        effective_query = query
        follow_note: str | None = None
        if history:
            employees = await self._load_employees()
            follow = resolve_follow_up(query, history, employees=employees)
            if follow is not None:
                effective_query = follow.resolved_query
                follow_note = follow.note
                logger.info("多轮追问解析：{} -> {}", query, effective_query)

        sub_questions = decompose_query(effective_query)
        is_composite = len(sub_questions) > 1

        started_at = time.monotonic()
        final_sql: str | None = None
        row_count: int | None = None
        status = "ok"
        answer_type: str | None = None
        answer_text: str | None = None
        result_snapshot: list | None = None
        node_timings: dict[str, int] = {}
        segments: list[dict] | None = None
        caliber_snapshot: dict | None = None
        finished = False
        watermark: dict | None = None

        query_id = await self._create_log(user, query)
        try:
            yield _to_sse({"type": "start", "query_id": query_id})

            watermark = await get_watermark(self.dw_mysql_repository)
            if watermark:
                yield _to_sse(
                    {
                        "type": "watermark",
                        "text": watermark["text"],
                        "facts": watermark["facts"],
                    }
                )

            if follow_note:
                yield _to_sse(
                    {
                        "type": "follow_up",
                        "note": follow_note,
                        "resolved_query": effective_query,
                    }
                )

            if is_composite:
                yield _to_sse(
                    {
                        "type": "decompose",
                        "sub_questions": sub_questions,
                        "count": len(sub_questions),
                    }
                )
                segments = []
                any_ok = False
                any_error = False
                total_rows = 0
                sql_parts: list[str] = []
                summary_parts: list[str] = []

                for idx, sub_query in enumerate(sub_questions):
                    seg_started = time.monotonic()
                    yield _to_sse({"type": "segment_start", "index": idx, "query": sub_query})
                    out: dict = {}
                    async for event in self._run_single(
                        sub_query, user, context, started_at, watermark, out
                    ):
                        yield _to_sse({**event, "segment_index": idx})
                    seg_elapsed = int((time.monotonic() - seg_started) * 1000)
                    for key, value in (out.get("node_timings") or {}).items():
                        node_timings[key] = node_timings.get(key, 0) + value
                    seg = {
                        "index": idx,
                        "query": sub_query,
                        "status": out.get("status") or "error",
                        "answer_type": out.get("answer_type"),
                        "answer_text": out.get("answer_text"),
                        "sql": out.get("final_sql"),
                        "result": _json_snapshot(out.get("result")),
                        "row_count": out.get("row_count"),
                        "elapsed_ms": seg_elapsed,
                        "caliber": out.get("caliber"),
                    }
                    segments.append(seg)
                    if seg["sql"]:
                        sql_parts.append(f"-- 子问题 {idx + 1}：{sub_query}\n{seg['sql']}")
                    if seg["row_count"] is not None:
                        total_rows += seg["row_count"]
                    if seg["status"] == "ok":
                        any_ok = True
                    if seg["status"] in ("error", "rejected"):
                        any_error = True
                    if seg["answer_text"]:
                        summary_parts.append(f"{idx + 1}) {seg['answer_text']}")
                    yield _to_sse(
                        {
                            "type": "segment_end",
                            "index": idx,
                            "status": seg["status"],
                            "answer_type": seg["answer_type"],
                            "row_count": seg["row_count"],
                            "elapsed_ms": seg_elapsed,
                        }
                    )

                final_sql = "\n\n".join(sql_parts) or None
                row_count = total_rows or None
                status = "error" if (any_error and not any_ok) else "ok"
                answer_text = (
                    "；".join(summary_parts)
                    if summary_parts
                    else f"共 {len(segments)} 个子问题"
                )[:4000]
            else:
                out = {}
                async for event in self._run_single(
                    effective_query, user, context, started_at, watermark, out
                ):
                    yield _to_sse(event)
                final_sql = out.get("final_sql")
                row_count = out.get("row_count")
                status = out.get("status") or "ok"
                answer_type = out.get("answer_type")
                answer_text = out.get("answer_text")
                result_snapshot = _json_snapshot(out.get("result"))
                node_timings = out.get("node_timings") or {}
                caliber_snapshot = out.get("caliber")
            finished = True

        finally:
            if not finished and status == "ok":
                status = "error"
                answer_text = answer_text or "请求中断或异常结束"
            total_elapsed_ms = int((time.monotonic() - started_at) * 1000)
            logger.info(
                "问数总耗时：user={} question={} total_ms={} nodes={} composite={}",
                user.user_id,
                query,
                total_elapsed_ms,
                node_timings,
                is_composite,
            )
            if query_id is not None:
                try:
                    await self.app_mysql_repository.finalize_query_log(
                        log_id=query_id,
                        final_sql=final_sql,
                        status=status,
                        answer_type=answer_type,
                        answer_text=answer_text,
                        result_json=result_snapshot,
                        row_count=row_count,
                        elapsed_ms=total_elapsed_ms,
                        node_timings=node_timings,
                        request_id=request_id_ctx_var.get(),
                        segments_json=segments,
                        caliber_json=caliber_snapshot,
                    )
                except Exception:
                    logger.exception("写查询日志失败（不影响本次回答）")

    async def _run_single(
        self,
        run_query: str,
        user: User,
        context: DataAgentContext,
        started_at: float,
        watermark: dict | None,
        out: dict,
    ):
        """跑一次单问工作流，事件逐个 yield 出去，最终结果汇总写入 out。"""

        state = DataAgentState(query=run_query)
        out.update(
            {
                "final_sql": None,
                "status": "ok",
                "answer_type": None,
                "answer_text": None,
                "result": None,
                "row_count": None,
                "node_timings": {},
                "metric_names": [],
                "caliber": None,
            }
        )
        last_mark = time.monotonic()
        timings: dict[str, int] = out["node_timings"]

        try:
            async for chunk in graph.astream(
                input=state, context=context, stream_mode="updates"
            ):
                for node_name, node_update in chunk.items():
                    now = time.monotonic()
                    node_ms = int((now - last_mark) * 1000)
                    last_mark = now
                    timings[node_name] = timings.get(node_name, 0) + node_ms
                    elapsed_ms = int((now - started_at) * 1000)
                    logger.info(
                        "节点耗时：user={} node={} node_ms={} elapsed_ms={}",
                        user.user_id,
                        node_name,
                        node_ms,
                        elapsed_ms,
                    )

                    # 节点没有写入状态时（返回 {}），updates 流里会是 None
                    node_update = node_update or {}
                    yield {
                        "type": "progress",
                        "node": node_name,
                        "label": NODE_LABELS.get(node_name, node_name),
                        "node_ms": node_ms,
                        "elapsed_ms": elapsed_ms,
                    }

                    if node_name == "scope_gate" and node_update.get("answer"):
                        out["answer_type"] = node_update.get("answer_type")
                        out["status"] = out["answer_type"] or "ok"
                        out["answer_text"] = node_update["answer"]
                        yield {
                            "type": "answer",
                            "answer_type": out["answer_type"],
                            "message": node_update["answer"],
                        }

                    if node_name == "filter_metric":
                        out["metric_names"] = [
                            str(m.get("name"))
                            for m in (node_update.get("metric_infos") or [])
                            if isinstance(m, dict) and m.get("name")
                        ]

                    if node_name == "generate_sql":
                        yield {"type": "sql", "sql": node_update["sql"]}

                    if node_name == "apply_row_policy" and node_update.get("row_policy_note"):
                        yield {
                            "type": "sql_final",
                            "sql": node_update.get("sql"),
                            "note": node_update["row_policy_note"],
                        }

                    if node_name in ("generate_sql", "correct_sql", "apply_row_policy"):
                        out["final_sql"] = node_update.get("sql") or out["final_sql"]

                    if node_name == "run_sql":
                        result = node_update.get("result") or []
                        out["row_count"] = len(result)
                        out["result"] = result
                        out["answer_text"] = (
                            f"查询完成，返回 {len(result)} 行数据"
                            if result
                            else "查询完成，无返回行"
                        )
                        yield {"type": "result", "result": result}

            if out["status"] == "ok" and out["metric_names"]:
                caliber = build_caliber(
                    out["metric_names"],
                    out.get("final_sql"),
                    out.get("result"),
                    watermark,
                )
                if caliber:
                    out["caliber"] = caliber
                    yield {"type": "caliber", "caliber": caliber}

        except RowPolicyDenied as e:
            out["status"] = "rejected"
            out["answer_text"] = str(e)
            logger.warning("问数请求被行级权限拒绝：{}", e)
            yield {"type": "error", "message": str(e)}

        except Exception as e:
            out["status"] = "error"
            out["answer_text"] = f"{type(e).__name__}: {e}"
            logger.exception("问数工作流执行失败")
            yield {"type": "error", "message": f"{type(e).__name__}: {e}"}

    async def _load_employees(self) -> list[dict]:
        try:
            return await self.dw_mysql_repository.list_employees()
        except Exception as e:
            logger.warning("读取 dim_employee 失败，跳过多轮人员替换：{}: {}", type(e).__name__, e)
            return []

    async def _create_log(self, user: User, query: str) -> int | None:
        try:
            return await self.app_mysql_repository.create_query_log(
                user_id=user.user_id,
                question=query,
                created_at=datetime.now(),
            )
        except Exception:
            logger.exception("创建查询日志失败（不影响本次回答）")
            try:
                await self.app_mysql_repository.session.rollback()
            except Exception:
                pass
            return None
