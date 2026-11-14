"""JOIN 关联键与外键一致性校验 + 一对多扇出防护（确定性 SQL 守卫）。

语义层 conf/meta_config.yaml 里每个 foreign_key 字段的描述都写了
「关联 dim_xxx/fact_xxx 表」。这里据此校验每条 JOIN ON 的等值关联键
是否真的构成「外键 = 目标表主键」，并检测聚合前的一对多扇出。
"""

from dataclasses import dataclass

import sqlglot
from sqlglot import exp

from app.agent.semantic_layer import SemanticLayer, get_semantic_layer


@dataclass(frozen=True)
class JoinIssue:
    left: str
    right: str
    left_table: str
    left_column: str
    right_table: str
    right_column: str
    left_fk_target: str | None
    right_fk_target: str | None

    def describe(self, layer: SemanticLayer) -> str:
        parts = []
        if self.left_fk_target and self.left_fk_target != self.right_table:
            parts.append(f"{self.left_table}.{self.left_column} 是外键，语义层定义它关联 {self.left_fk_target} 表，不是 {self.right_table}")
        if self.right_fk_target and self.right_fk_target != self.left_table:
            parts.append(f"{self.right_table}.{self.right_column} 是外键，语义层定义它关联 {self.right_fk_target} 表，不是 {self.left_table}")
        if not parts:
            parts.append(
                f"{self.left_table}.{self.left_column} 与 {self.right_table}.{self.right_column} 不是「外键 = 目标表主键」关系"
            )
        return f"{self.left} = {self.right}（" + "；".join(parts) + "）"


def _scope_tables(select: exp.Select) -> dict[str, str]:
    tables: dict[str, str] = {}
    from_clause = select.args.get("from_")
    if from_clause is not None and isinstance(from_clause.this, exp.Table):
        tables[from_clause.this.alias_or_name.lower()] = from_clause.this.name.lower()
    for join in select.args.get("joins") or []:
        if isinstance(join.this, exp.Table):
            tables[join.this.alias_or_name.lower()] = join.this.name.lower()
    return tables


def _is_valid_pair(
    layer: SemanticLayer,
    left_table: str,
    left_column: str,
    right_table: str,
    right_column: str,
) -> bool:
    left_fk = layer.foreign_keys.get((left_table, left_column))
    if left_fk == right_table and right_column in layer.primary_keys.get(right_table, frozenset()):
        return True
    right_fk = layer.foreign_keys.get((right_table, right_column))
    if right_fk == left_table and left_column in layer.primary_keys.get(left_table, frozenset()):
        return True
    # 同名列主键对接（罕见，保守放行）
    if (
        left_column == right_column
        and left_column in layer.primary_keys.get(left_table, frozenset())
        and left_column in layer.primary_keys.get(right_table, frozenset())
    ):
        return True
    return False


def find_invalid_join_keys(sql: str, layer: SemanticLayer | None = None) -> list[JoinIssue]:
    layer = layer or get_semantic_layer()
    issues: list[JoinIssue] = []
    try:
        root = sqlglot.parse_one(sql or "", read="mysql")
    except Exception:
        return issues

    for select in root.find_all(exp.Select):
        tables = _scope_tables(select)
        for join in select.args.get("joins") or []:
            on = join.args.get("on")
            if on is None:
                continue
            for eq in on.find_all(exp.EQ):
                left, right = eq.this, eq.expression
                if not (isinstance(left, exp.Column) and isinstance(right, exp.Column)):
                    continue
                left_alias = (left.table or "").lower()
                right_alias = (right.table or "").lower()
                if not left_alias or not right_alias:
                    continue
                if left_alias not in tables or right_alias not in tables:
                    continue
                if left_alias == right_alias:
                    continue
                left_table, right_table = tables[left_alias], tables[right_alias]
                left_column, right_column = left.name.lower(), right.name.lower()
                if _is_valid_pair(layer, left_table, left_column, right_table, right_column):
                    continue
                issues.append(
                    JoinIssue(
                        left=f"{left_alias}.{left_column}",
                        right=f"{right_alias}.{right_column}",
                        left_table=left_table,
                        left_column=left_column,
                        right_table=right_table,
                        right_column=right_column,
                        left_fk_target=layer.foreign_keys.get((left_table, left_column)),
                        right_fk_target=layer.foreign_keys.get((right_table, right_column)),
                    )
                )
    return issues


def _nearest_select(node: exp.Expression) -> exp.Select | None:
    parent = node.parent
    while parent is not None and not isinstance(parent, exp.Select):
        parent = parent.parent
    return parent if isinstance(parent, exp.Select) else None


def find_fanout_risks(sql: str, layer: SemanticLayer | None = None) -> list[str]:
    """一对多 JOIN 后直接聚合父表列 / 兄弟多子表同时聚合的扇出风险。"""

    layer = layer or get_semantic_layer()
    risks: list[str] = []
    try:
        root = sqlglot.parse_one(sql or "", read="mysql")
    except Exception:
        return risks

    for select in root.find_all(exp.Select):
        tables = _scope_tables(select)
        # 父别名 -> 子别名集合（一对多：父表主键 = 子表外键）
        one_to_many: dict[str, set[str]] = {}
        edges: list[tuple[str, str]] = []
        for join in select.args.get("joins") or []:
            on = join.args.get("on")
            if on is None:
                continue
            for eq in on.find_all(exp.EQ):
                left, right = eq.this, eq.expression
                if not (isinstance(left, exp.Column) and isinstance(right, exp.Column)):
                    continue
                left_alias = (left.table or "").lower()
                right_alias = (right.table or "").lower()
                if left_alias not in tables or right_alias not in tables or left_alias == right_alias:
                    continue
                left_table, right_table = tables[left_alias], tables[right_alias]
                left_column, right_column = left.name.lower(), right.name.lower()
                if (
                    layer.foreign_keys.get((left_table, left_column)) == right_table
                    and right_column in layer.primary_keys.get(right_table, frozenset())
                ):
                    one_to_many.setdefault(right_alias, set()).add(left_alias)
                    edges.append((right_alias, left_alias))
                elif (
                    layer.foreign_keys.get((right_table, right_column)) == left_table
                    and left_column in layer.primary_keys.get(left_table, frozenset())
                ):
                    one_to_many.setdefault(left_alias, set()).add(right_alias)
                    edges.append((left_alias, right_alias))
        if not edges:
            continue

        parent_aliases = {parent for parent, _ in edges}
        many_aliases = {child for _, child in edges}

        for projection in select.expressions:
            for agg in projection.find_all(exp.AggFunc):
                if _nearest_select(agg) is not select:
                    continue
                columns = list(agg.find_all(exp.Column))
                if not columns:
                    continue
                column = columns[0]
                qualifier = (column.table or "").lower()
                if not qualifier:
                    continue
                is_distinct = isinstance(agg.this, exp.Distinct)
                agg_name = type(agg).__name__.upper()

                if qualifier in parent_aliases and not is_distinct:
                    children = sorted(one_to_many.get(qualifier, set()))
                    risks.append(
                        f"对父表别名 {qualifier}.{column.name} 做 {agg_name} 时，"
                        f"同一层 JOIN 了子表 {','.join(children)}（一对多）会把父表行数按子表行数放大；"
                        "请先按主键去重（COUNT(DISTINCT 父表主键)），或把子表聚合成子查询后再关联"
                    )
                if qualifier in many_aliases:
                    for parent, children in one_to_many.items():
                        if qualifier in children and len(children) > 1:
                            risks.append(
                                f"同一层同时 JOIN 了多个子表 {sorted(children)}，"
                                f"对 {qualifier}.{column.name} 做 {agg_name} 会被兄弟子表的行数放大；"
                                "请把各子表分别聚合到子查询，再按父表主键关联（不能在同一层直接聚合）"
                            )
    return risks
