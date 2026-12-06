"""召回消融实验：三路召回（字段向量 / 取值 ES / 指标向量）各自贡献多少。

对评测集中带 Golden SQL 的题（80 题里的 57 题），分别跑三组配置：

============  ============  ============  ============
配置           字段向量       取值 ES       指标向量
============  ============  ============  ============
all（三路全开）  ✓             ✓             ✓
no_es（去 ES）   ✓             ✗             ✓
no_vec（去向量） ✗             ✓             ✗
============  ============  ============  ============

判定口径：

- **期望表**：Golden SQL 解析出的物理表（用 sqlglot，排除 CTE 名）。
- **期望指标**：问题文本按 `conf/meta_config.yaml` 的指标名 / 别名做最长匹配，
  另补 4 道换了说法但明显指向已建模指标的题（见 ``METRIC_SUPPLEMENT``）。
  没有对应已建模指标的题（如落标原因分布）不进入指标命中率分母。
- **命中**：在 ``merge_retrieved_info`` 之后（三路召回合并成候选表 / 指标，
  重排与 LLM 过滤之前）统计。表命中 = 期望表全部出现在候选表中；
  指标命中 = 期望指标全部出现在候选指标中。同时记录按「期望元素覆盖比例」
  的微平均，避免多表题因缺一张维表被一票否决后看不出程度。
- **公平性**：每一路的候选对同一道题只跑一次，三组配置复用同一份候选再分别
  merge。这样三组差异只来自「去掉哪一路」，不混入 LLM 关键词扩展的随机性。

用法::

    uv run python -m app.scripts.eval_recall_ablation
"""

import argparse
import asyncio
import io
import json
import re
import sys
from datetime import date
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import sqlglot
from sqlglot import exp

from app.agent.context import DataAgentContext
from app.agent.nodes.extract_keywords import extract_keywords
from app.agent.nodes.merge_retrieved_info import merge_retrieved_info
from app.agent.nodes.recall_column import recall_column
from app.agent.nodes.recall_metric import recall_metric
from app.agent.nodes.recall_value import recall_value
from app.agent.semantic_layer import load_meta_config
from app.clients.embedding_client import embedding_client_manager
from app.clients.es_client import es_client_manager
from app.clients.mysql_client import dw_mysql_client_manager, meta_mysql_client_manager
from app.clients.qdrant_client import qdrant_client_manager
from app.clients.rerank_client import rerank_client
from app.entities.user import ROLE_ADMIN, User
from app.repositories.es.value_es_repository import ValueESRepository
from app.repositories.mysql.dw.dw_mysql_repository import DWMySQLRepository
from app.repositories.mysql.meta.meta_mysql_repository import MetaMySQLRepository
from app.repositories.qdrant.column_qdrant_repository import ColumnQdrantRepository
from app.repositories.qdrant.metric_qdrant_repository import MetricQdrantRepository

EVAL_DIR = Path(__file__).resolve().parents[2] / "eval"
QUESTIONS_V1 = EVAL_DIR / "questions.md"
QUESTIONS_V2 = EVAL_DIR / "questions-v2.md"

# 换了说法、但期望指标很明确的题（最长匹配漏掉的 4 道）。
METRIC_SUPPLEMENT: dict[str, set[str]] = {
    "S02": {"平均延期天数"},  # 平均延期多少天
    "B04": {"平均延期天数"},  # 平均延期多少天
    "S08": {"合同数"},  # 签了多少份合同
    "S09": {"合同数"},  # 各有多少份
}

GROUP_LABELS = {
    "all": "三路全开",
    "no_es": "去 ES",
    "no_vec": "去向量",
}

ADMIN_USER = User(
    user_id="admin",
    username="admin",
    password_hash="",
    display_name="召回消融评测",
    role=ROLE_ADMIN,
    employee_id=None,
    status="active",
)


class _Runtime:
    """只提供节点用到的 context 与 stream_writer，替代 LangGraph Runtime。"""

    def __init__(self, context):
        self.context = context
        self._messages: list = []

    def stream_writer(self, message):
        self._messages.append(message)


def parse_question_file(path: Path) -> dict[str, dict]:
    text = path.read_text(encoding="utf-8")
    parts = re.split(r"^### ([A-Z]\d+)\s*$", text, flags=re.M)
    parsed: dict[str, dict] = {}
    for i in range(1, len(parts), 2):
        qid, body = parts[i], parts[i + 1]
        qm = re.search(r"- \*\*问题\*\*：\s*(.+)", body)
        if not qm:
            continue
        sm = re.search(r"- \*\*Golden SQL\*\*：\s*\n```sql\n(.*?)```", body, re.S)
        parsed[qid] = {
            "id": qid,
            "question": qm.group(1).strip(),
            "golden_sql": sm.group(1).strip() if sm else None,
        }
    return parsed


def load_eval_questions() -> list[dict]:
    """合并 v1 与 v2（v2 覆盖同号题），返回带 Golden SQL 的题，按编号排序。"""

    merged = parse_question_file(QUESTIONS_V1)
    merged.update(parse_question_file(QUESTIONS_V2))
    items = [
        {"id": qid, "question": item["question"], "golden_sql": item["golden_sql"]}
        for qid, item in merged.items()
        if item["golden_sql"]
    ]
    return sorted(items, key=lambda x: x["id"])


def expected_tables(golden_sql: str) -> set[str]:
    tree = sqlglot.parse_one(golden_sql, read="mysql")
    cte_names = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    tables = set()
    for table in tree.find_all(exp.Table):
        name = table.name.lower()
        if name and name not in cte_names:
            tables.add(name)
    return tables


def _metric_terms() -> list[tuple[str, str]]:
    config = load_meta_config()
    terms: list[tuple[str, str]] = []
    for metric in config.metrics or []:
        terms.append((metric.name, metric.name))
        for alias in metric.alias or []:
            if alias and len(alias) >= 2:
                terms.append((alias, metric.name))
    terms.sort(key=lambda pair: len(pair[0]), reverse=True)
    return terms


def expected_metrics(question: str) -> set[str]:
    terms = _metric_terms()
    hits: set[str] = set()
    i = 0
    while i < len(question):
        for term, metric_name in terms:
            if question.startswith(term, i):
                hits.add(metric_name)
                i += len(term)
                break
        else:
            i += 1
    return hits


def _coverage(expected: set[str], actual: set[str]) -> float:
    if not expected:
        return 1.0
    return len(expected & actual) / len(expected)


def _group_stats(records: list[dict], group: str) -> dict:
    n = len(records)
    table_hits = sum(1 for r in records if r["groups"][group]["table_hit"])
    table_covs = [r["groups"][group]["table_coverage"] for r in records]
    metric_records = [r for r in records if r["expected_metrics"]]
    metric_hits = sum(
        1 for r in metric_records if r["groups"][group]["metric_hit"]
    )
    metric_covs = [r["groups"][group]["metric_coverage"] for r in metric_records]
    avg_tables = sum(r["groups"][group]["n_tables"] for r in records) / n if n else 0.0
    avg_metrics = (
        sum(r["groups"][group]["n_metrics"] for r in records) / n if n else 0.0
    )
    return {
        "label": GROUP_LABELS[group],
        "questions": n,
        "table_hits": table_hits,
        "table_hit_rate": round(table_hits / n, 4) if n else 0.0,
        "table_coverage_avg": round(sum(table_covs) / n, 4) if n else 0.0,
        "metric_questions": len(metric_records),
        "metric_hits": metric_hits,
        "metric_hit_rate": (
            round(metric_hits / len(metric_records), 4) if metric_records else 0.0
        ),
        "metric_coverage_avg": (
            round(sum(metric_covs) / len(metric_records), 4) if metric_records else 0.0
        ),
        "avg_candidate_tables": round(avg_tables, 2),
        "avg_candidate_metrics": round(avg_metrics, 2),
    }


def evaluate_question(question: dict, merged_by_group: dict[str, dict]) -> dict:
    exp_tables = expected_tables(question["golden_sql"])
    exp_metrics = expected_metrics(question["question"]) | METRIC_SUPPLEMENT.get(
        question["id"], set()
    )
    record = {
        "id": question["id"],
        "query": question["question"],
        "expected_tables": sorted(exp_tables),
        "expected_metrics": sorted(exp_metrics),
        "groups": {},
    }
    for group, merged in merged_by_group.items():
        tables = {t["name"].lower() for t in merged["table_infos"]}
        metrics = {m["name"] for m in merged["metric_infos"]}
        table_coverage = _coverage(exp_tables, tables)
        metric_coverage = _coverage(exp_metrics, metrics)
        record["groups"][group] = {
            "tables": sorted(tables),
            "metrics": sorted(metrics),
            "n_tables": len(tables),
            "n_metrics": len(metrics),
            "table_missing": sorted(exp_tables - tables),
            "metric_missing": sorted(exp_metrics - metrics),
            "table_coverage": round(table_coverage, 4),
            "metric_coverage": round(metric_coverage, 4),
            "table_hit": exp_tables <= tables,
            "metric_hit": exp_metrics <= metrics if exp_metrics else True,
        }
    return record


def build_summary(records: list[dict]) -> dict:
    groups = {
        group: _group_stats(records, group) for group in ("all", "no_es", "no_vec")
    }
    n = len(records)
    es_unique_table_hits = [
        r["id"]
        for r in records
        if r["groups"]["all"]["table_hit"] and not r["groups"]["no_es"]["table_hit"]
    ]
    vec_unique_table_hits = [
        r["id"]
        for r in records
        if r["groups"]["all"]["table_hit"] and not r["groups"]["no_vec"]["table_hit"]
    ]
    metric_records = [r for r in records if r["expected_metrics"]]
    vec_unique_metric_hits = [
        r["id"]
        for r in metric_records
        if r["groups"]["all"]["metric_hit"] and not r["groups"]["no_vec"]["metric_hit"]
    ]
    return {
        "date": date.today().isoformat(),
        "source_files": [QUESTIONS_V1.name, QUESTIONS_V2.name],
        "n_questions": n,
        "n_metric_questions": len(metric_records),
        "criterion": (
            "Golden SQL 物理表（sqlglot 解析，排除 CTE）与问题文本命中的已建模指标；"
            "在 merge_retrieved_info 之后统计覆盖命中"
        ),
        "groups": groups,
        "es_unique_table_hits": es_unique_table_hits,
        "vector_unique_table_hits": vec_unique_table_hits,
        "vector_unique_metric_hits": vec_unique_metric_hits,
        "table_missed_all": [r["id"] for r in records if not r["groups"]["all"]["table_hit"]],
        "metric_missed_all": [
            r["id"] for r in metric_records if not r["groups"]["all"]["metric_hit"]
        ],
    }


async def recall_one(question: str, runtime: _Runtime) -> dict:
    state = {"query": question, "alias_keywords": []}
    keywords_out = await extract_keywords(state, runtime)
    state["keywords"] = keywords_out["keywords"]
    col_out = await recall_column(state, runtime)
    val_out = await recall_value(state, runtime)
    met_out = await recall_metric(state, runtime)
    return {
        "columns": col_out["retrieved_column_infos"],
        "recall_scores": col_out.get("recall_scores") or {},
        "values": val_out["retrieved_value_infos"],
        "metrics": met_out["retrieved_metric_infos"],
    }


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--out-prefix",
        default=str(EVAL_DIR / f"ablation-{date.today().strftime('%Y%m%d')}"),
        help="输出文件前缀，会生成 <prefix>.jsonl 与 <prefix>-summary.json",
    )
    parser.add_argument(
        "--concurrency", type=int, default=4, help="召回阶段并发题数"
    )
    args = parser.parse_args()

    questions = load_eval_questions()
    print(f"载入带 Golden SQL 的评测题 {len(questions)} 道")

    qdrant_client_manager.init()
    embedding_client_manager.init()
    es_client_manager.init()
    meta_mysql_client_manager.init()
    dw_mysql_client_manager.init()

    records: list[dict] = []
    async with (
        meta_mysql_client_manager.session_factory() as meta_session,
        dw_mysql_client_manager.session_factory() as dw_session,
    ):
        meta_repo = MetaMySQLRepository(meta_session)
        dw_repo = DWMySQLRepository(dw_session)
        context = DataAgentContext(
            column_qdrant_repository=ColumnQdrantRepository(qdrant_client_manager.client),
            metric_qdrant_repository=MetricQdrantRepository(qdrant_client_manager.client),
            value_es_repository=ValueESRepository(es_client_manager.client),
            embedding_client=embedding_client_manager.client,
            meta_mysql_repository=meta_repo,
            dw_mysql_repository=dw_repo,
            rerank_client=rerank_client,
            user=ADMIN_USER,
        )
        runtime = _Runtime(context)

        semaphore = asyncio.Semaphore(max(1, args.concurrency))

        async def _recall(question: dict) -> dict:
            async with semaphore:
                last_error = None
                for attempt in range(2):
                    try:
                        return await recall_one(question["question"], runtime)
                    except Exception as exc:  # noqa: BLE001
                        last_error = exc
                        await asyncio.sleep(1.0 + attempt)
                raise RuntimeError(
                    f"[{question['id']}] 召回失败：{type(last_error).__name__}: {last_error}"
                )

        print("第一步：每道题跑一次三路召回（字段向量 / 取值 ES / 指标向量）...")
        recall_outputs = await asyncio.gather(
            *(_recall(q) for q in questions)
        )

        print("第二步：按三组配置分别 merge，并判定表 / 指标召回命中...")
        for question, paths in zip(questions, recall_outputs):
            merged_by_group = {}
            for group, use_value, use_vector in (
                ("all", True, True),
                ("no_es", False, True),
                ("no_vec", True, False),
            ):
                merge_state = {
                    "retrieved_column_infos": paths["columns"] if use_vector else [],
                    "retrieved_value_infos": paths["values"] if use_value else [],
                    "retrieved_metric_infos": paths["metrics"] if use_vector else [],
                }
                merged = await merge_retrieved_info(merge_state, runtime)
                merged_by_group[group] = merged
            record = evaluate_question(question, merged_by_group)
            records.append(record)
            g = record["groups"]
            print(
                f"[{question['id']}] 表命中 all={int(g['all']['table_hit'])} "
                f"no_es={int(g['no_es']['table_hit'])} no_vec={int(g['no_vec']['table_hit'])}"
                f" | 指标命中({len(record['expected_metrics'])}) "
                f"all={int(g['all']['metric_hit'])} no_es={int(g['no_es']['metric_hit'])} "
                f"no_vec={int(g['no_vec']['metric_hit'])}",
                flush=True,
            )

    await qdrant_client_manager.close()
    await es_client_manager.close()
    await meta_mysql_client_manager.close()
    await dw_mysql_client_manager.close()

    summary = build_summary(records)

    raw_path = Path(args.out_prefix + ".jsonl")
    summary_path = Path(args.out_prefix + "-summary.json")
    with raw_path.open("w", encoding="utf-8") as f:
        for record in records:
            f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print()
    print("=== 召回消融汇总 ===")
    header = (
        f"{'配置':<10}{'表命中率':>10}{'表覆盖':>9}"
        f"{'指标命中率':>12}{'指标覆盖':>10}"
        f"{'平均候选表':>10}{'平均候选指标':>12}"
    )
    print(header)
    print("-" * 90)
    for group in ("all", "no_es", "no_vec"):
        s = summary["groups"][group]
        print(
            f"{s['label']:<10}{s['table_hit_rate']:>10.1%}{s['table_coverage_avg']:>9.1%}"
            f"{s['metric_hit_rate']:>12.1%}{s['metric_coverage_avg']:>10.1%}"
            f"{s['avg_candidate_tables']:>10.2f}{s['avg_candidate_metrics']:>12.2f}"
        )
    print()
    print("表命中明细：")
    for group in ("all", "no_es", "no_vec"):
        s = summary["groups"][group]
        print(
            f"  {s['label']}: 表 {s['table_hits']}/{s['questions']}，"
            f"指标 {s['metric_hits']}/{s['metric_questions']}，"
            f"平均候选表 {s['avg_candidate_tables']}，平均候选指标 {s['avg_candidate_metrics']}"
        )
    print("去 ES 后独有的表命中（说明 ES 带来的）：", summary["es_unique_table_hits"])
    print("去向量后独有的表命中（说明向量带来的）：", summary["vector_unique_table_hits"])
    print("去向量后独有的指标命中：", summary["vector_unique_metric_hits"])
    print("三路全开仍未命中的表题：", summary["table_missed_all"])
    print("三路全开仍未命中的指标题：", summary["metric_missed_all"])
    print()
    print(f"原始结果已写入 {raw_path}")
    print(f"汇总已写入 {summary_path}")


if __name__ == "__main__":
    asyncio.run(main())
