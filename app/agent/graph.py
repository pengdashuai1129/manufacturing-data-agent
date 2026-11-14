
from langgraph.constants import END, START
from langgraph.graph import StateGraph

from app.agent.context import DataAgentContext
from app.agent.nodes.add_extra_context import add_extra_context
from app.agent.nodes.apply_row_policy import apply_row_policy
from app.agent.nodes.correct_sql import correct_sql
from app.agent.nodes.extract_keywords import extract_keywords
from app.agent.nodes.filter_metric import filter_metric
from app.agent.nodes.filter_table import filter_table
from app.agent.nodes.generate_sql import generate_sql
from app.agent.nodes.merge_retrieved_info import merge_retrieved_info
from app.agent.nodes.recall_column import recall_column
from app.agent.nodes.recall_metric import recall_metric
from app.agent.nodes.recall_value import recall_value
from app.agent.nodes.rerank_retrieved_info import rerank_retrieved_info
from app.agent.nodes.run_sql import run_sql
from app.agent.nodes.scope_gate import scope_gate
from app.agent.nodes.validate_sql import validate_sql
from app.agent.state import DataAgentState


graph_builder = StateGraph(state_schema=DataAgentState, context_schema=DataAgentContext)

graph_builder.add_node("scope_gate", scope_gate)
graph_builder.add_node("extract_keywords", extract_keywords)
graph_builder.add_node("recall_column", recall_column)
graph_builder.add_node("recall_value", recall_value)
graph_builder.add_node("recall_metric", recall_metric)
graph_builder.add_node("merge_retrieved_info", merge_retrieved_info)
graph_builder.add_node("rerank_retrieved_info", rerank_retrieved_info)
graph_builder.add_node("filter_table", filter_table)
graph_builder.add_node("filter_metric", filter_metric)
graph_builder.add_node("add_extra_context", add_extra_context)
graph_builder.add_node("generate_sql", generate_sql)
graph_builder.add_node("validate_sql", validate_sql)
graph_builder.add_node("correct_sql", correct_sql)
graph_builder.add_node("apply_row_policy", apply_row_policy)
graph_builder.add_node("run_sql", run_sql)


graph_builder.add_edge(START, "scope_gate")

graph_builder.add_conditional_edges(
    source="scope_gate",
    path=lambda state: "end" if state.get("answer_type") else "extract_keywords",
    path_map={
        "end": END,
        "extract_keywords": "extract_keywords",
    },
)

graph_builder.add_edge("extract_keywords", "recall_column")
graph_builder.add_edge("extract_keywords", "recall_value")
graph_builder.add_edge("extract_keywords", "recall_metric")

graph_builder.add_edge("recall_column", "merge_retrieved_info")
graph_builder.add_edge("recall_value", "merge_retrieved_info")
graph_builder.add_edge("recall_metric", "merge_retrieved_info")

graph_builder.add_edge("merge_retrieved_info", "rerank_retrieved_info")

graph_builder.add_edge("rerank_retrieved_info", "filter_table")
graph_builder.add_edge("rerank_retrieved_info", "filter_metric")

graph_builder.add_edge("filter_table", "add_extra_context")
graph_builder.add_edge("filter_metric", "add_extra_context")
graph_builder.add_edge("add_extra_context", "generate_sql")
graph_builder.add_edge("generate_sql", "validate_sql")

graph_builder.add_conditional_edges(
    source="validate_sql",
    path=lambda state: "apply_row_policy" if state["error"] is None else "correct_sql",
    path_map={
        "apply_row_policy": "apply_row_policy",
        "correct_sql": "correct_sql",
    },
)

graph_builder.add_edge("correct_sql", "apply_row_policy")

graph_builder.add_edge("apply_row_policy", "run_sql")
graph_builder.add_edge("run_sql", END)

graph = graph_builder.compile()
