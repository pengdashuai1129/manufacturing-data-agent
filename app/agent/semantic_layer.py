"""语义层只读视图：从 conf/meta_config.yaml 生成「已建模清单」和主外键关系。

scope_gate 的字段 / 指标清单、validate_sql 与 correct_sql 的关联键校验
都从这里取数据，避免手写清单漏列或与元数据脱节。
"""

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import re

from omegaconf import OmegaConf

from app.conf.meta_config import MetaConfig

META_CONFIG_PATH = Path(__file__).resolve().parents[2] / "conf" / "meta_config.yaml"

_FK_TARGET_RE = re.compile(r"关联\s*((?:dim|fact)_[a-z0-9_]+)\s*表")


@dataclass(frozen=True)
class SemanticLayer:
    tables: tuple[str, ...]
    metrics: tuple[str, ...]
    columns_by_table: dict[str, tuple[str, ...]]
    primary_keys: dict[str, frozenset[str]]
    # (table, column) -> 外键指向的表
    foreign_keys: dict[tuple[str, str], str]
    # 去重后的所有可识别业务词（字段名 / 字段别名 / 指标名 / 指标别名 / 表名）
    all_terms: tuple[str, ...]

    @property
    def column_count(self) -> int:
        return sum(len(cols) for cols in self.columns_by_table.values())


def load_meta_config(path: Path = META_CONFIG_PATH) -> MetaConfig:
    context = OmegaConf.load(path)
    schema = OmegaConf.structured(MetaConfig)
    return OmegaConf.to_object(OmegaConf.merge(schema, context))


@lru_cache(maxsize=1)
def get_semantic_layer() -> SemanticLayer:
    config = load_meta_config()

    tables: list[str] = []
    columns_by_table: dict[str, tuple[str, ...]] = {}
    primary_keys: dict[str, frozenset[str]] = {}
    foreign_keys: dict[tuple[str, str], str] = {}
    metric_names: list[str] = []
    terms: set[str] = set()

    for table in config.tables or []:
        tables.append(table.name)
        columns_by_table[table.name] = tuple(col.name for col in table.columns)
        terms.add(table.name)
        pks: set[str] = set()
        for col in table.columns:
            terms.add(col.name)
            terms.update(a for a in (col.alias or []) if a)
            if col.role == "primary_key":
                pks.add(col.name)
            elif col.role == "foreign_key":
                match = _FK_TARGET_RE.search(col.description or "")
                if match:
                    foreign_keys[(table.name, col.name)] = match.group(1)
        primary_keys[table.name] = frozenset(pks)

    for metric in config.metrics or []:
        metric_names.append(metric.name)
        terms.add(metric.name)
        terms.update(a for a in (metric.alias or []) if a)

    return SemanticLayer(
        tables=tuple(tables),
        metrics=tuple(metric_names),
        columns_by_table=columns_by_table,
        primary_keys=primary_keys,
        foreign_keys=foreign_keys,
        all_terms=tuple(sorted(terms)),
    )


def modeled_tables_text(layer: SemanticLayer | None = None) -> str:
    layer = layer or get_semantic_layer()
    return "、".join(layer.tables)


def modeled_metrics_text(layer: SemanticLayer | None = None) -> str:
    layer = layer or get_semantic_layer()
    return "、".join(layer.metrics)


def modeled_fields_text(layer: SemanticLayer | None = None) -> str:
    layer = layer or get_semantic_layer()
    return "；".join(
        f"{table}：{'、'.join(columns)}"
        for table, columns in layer.columns_by_table.items()
    )


def find_modeled_term(query: str, layer: SemanticLayer | None = None) -> str | None:
    """问题里能命中的已建模业务词（字段名 / 别名 / 指标名 / 别名），命中不到返回 None。"""

    layer = layer or get_semantic_layer()
    text = query or ""
    hits = [term for term in layer.all_terms if len(term) >= 2 and term in text]
    if not hits:
        return None
    return max(hits, key=len)
