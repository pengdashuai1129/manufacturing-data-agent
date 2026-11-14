"""Bad Case（用户反馈「不对」）导出为评测草稿。

草稿区固定写到 eval/bad-cases-draft.md，不污染正式题集 eval/questions-v2.md。
每条记录带 ``<!-- bad-case-id: <query_log.id> -->`` 标记，重复导出自动跳过。
"""

import json
from pathlib import Path

DRAFT_PATH = Path(__file__).resolve().parents[2] / "eval" / "bad-cases-draft.md"

DRAFT_HEADER = (
    "# Bad Case 评测草稿（草稿区）\n"
    "\n"
    "> 由问数页「不对」反馈导出，**不是正式题集**，不参与 `eval/questions-v2.md` 的 80 题评测。\n"
    "> 每条带 `<!-- bad-case-id: <query_log.id> -->` 标记用于去重；\n"
    "> 确认口径后人工改写成正式题（补齐「期望行为」与 Golden SQL），再并入正式题集。\n"
    "\n"
)


def _result_preview(result_json) -> str:
    if not result_json:
        return ""
    if isinstance(result_json, list):
        rows = result_json[:10]
    else:
        rows = result_json
    text = json.dumps(rows, ensure_ascii=False, default=str)
    return text[:1000] + ("…" if len(text) > 1000 else "")


def render_bad_case(record: dict) -> str:
    reason = (record.get("feedback_reason") or "").strip() or "（未填写）"
    sql = (record.get("final_sql") or "").strip() or "（未生成 SQL）"
    answer = (record.get("answer_text") or "").strip() or "（无）"
    feedback_at = record.get("feedback_at") or record.get("created_at") or ""
    lines = [
        f"<!-- bad-case-id: {record['id']} -->",
        f"### BC-{record['id']}（待定稿）",
        "",
        f"- **问题**：{record.get('question') or ''}",
        f"- **反馈来源**：{record.get('user_id') or '未知账号'}"
        f"（{feedback_at}）标记「不对」",
        f"- **反馈原因**：{reason}",
        f"- **当时状态**：{record.get('status') or '未知'}",
        "- **期望行为**：（待补充：应该澄清 / 拒答 / 出数，以及口径要点）",
        f"- **当时的回答 / 摘要**：{answer}",
        "- **当时的 SQL**：",
        "",
        "```sql",
        sql,
        "```",
    ]
    preview = _result_preview(record.get("result_json"))
    if preview:
        lines += ["", f"- **当时结果（前 10 行）**：`{preview}`"]
    lines.append("")
    return "\n".join(lines) + "\n"


def append_bad_cases(records: list[dict], path: Path = DRAFT_PATH) -> dict:
    """把反馈为「不对」的记录追加到草稿区；按 query_log.id 去重。"""

    path = Path(path)
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    marker_present = set()
    for record in records:
        marker = f"<!-- bad-case-id: {record.get('id')} -->"
        if marker in existing:
            marker_present.add(record.get("id"))

    blocks: list[str] = []
    skipped = 0
    for record in records:
        if record.get("id") in marker_present:
            skipped += 1
            continue
        blocks.append(render_bad_case(record))

    if not blocks:
        return {
            "appended": 0,
            "skipped": skipped,
            "path": str(path),
        }

    if not existing:
        existing = DRAFT_HEADER
    elif not existing.endswith("\n"):
        existing += "\n"
    new_content = existing + ("\n" if not existing.endswith("\n\n") else "") + "\n".join(blocks)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(new_content, encoding="utf-8")
    return {
        "appended": len(blocks),
        "skipped": skipped,
        "path": str(path),
    }
