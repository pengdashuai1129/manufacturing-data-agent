import tempfile
import unittest
from pathlib import Path

from pydantic import ValidationError

from app.api.schemas.feedback_schema import FeedbackSchema
from app.services.bad_case_service import DRAFT_HEADER, append_bad_cases, render_bad_case

RECORD = {
    "id": 101,
    "user_id": "boss",
    "question": "2026 年各业务员合同额",
    "final_sql": "SELECT SUM(amount) FROM fact_order",
    "status": "ok",
    "answer_type": None,
    "answer_text": "查询完成，返回 3 行数据",
    "result_json": [{"币种": "CNY", "金额": "100.00"}],
    "row_count": 1,
    "elapsed_ms": 3200,
    "node_timings": {"generate_sql": 1500},
    "feedback": "down",
    "feedback_reason": "把 USD 也加进来了",
    "feedback_at": "2026-06-30T12:00:00",
    "created_at": "2026-06-30T11:59:50",
}


class BadCaseDraftTest(unittest.TestCase):
    def test_render_contains_question_reason_sql_and_marker(self):
        text = render_bad_case(RECORD)
        self.assertIn("<!-- bad-case-id: 101 -->", text)
        self.assertIn("2026 年各业务员合同额", text)
        self.assertIn("把 USD 也加进来了", text)
        self.assertIn("SELECT SUM(amount) FROM fact_order", text)
        self.assertIn("待补充", text)

    def test_append_creates_draft_with_header_and_dedupes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad-cases-draft.md"
            first = append_bad_cases([RECORD], path=path)
            self.assertEqual(first["appended"], 1)
            self.assertEqual(first["skipped"], 0)
            content = path.read_text(encoding="utf-8")
            self.assertTrue(content.startswith(DRAFT_HEADER))
            self.assertIn("BC-101", content)

            second = append_bad_cases([RECORD], path=path)
            self.assertEqual(second["appended"], 0)
            self.assertEqual(second["skipped"], 1)
            self.assertEqual(path.read_text(encoding="utf-8"), content)

            extra = dict(RECORD, id=102, question="另一个坏例")
            third = append_bad_cases([RECORD, extra], path=path)
            self.assertEqual(third["appended"], 1)
            self.assertEqual(third["skipped"], 1)
            content = path.read_text(encoding="utf-8")
            self.assertIn("BC-101", content)
            self.assertIn("BC-102", content)


class FeedbackSchemaTest(unittest.TestCase):
    def test_accepts_up_and_down(self):
        self.assertEqual(FeedbackSchema(query_id=1, feedback="up").feedback, "up")
        self.assertEqual(
            FeedbackSchema(query_id=1, feedback="down", reason="口径错了").reason,
            "口径错了",
        )

    def test_rejects_unknown_feedback(self):
        with self.assertRaises(ValidationError):
            FeedbackSchema(query_id=1, feedback="maybe")


if __name__ == "__main__":
    unittest.main()
