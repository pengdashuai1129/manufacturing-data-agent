
from datetime import datetime

from sqlalchemy import JSON, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class QueryLogMySQL(Base):

    __tablename__ = "query_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True, comment="自增编号")
    user_id: Mapped[str | None] = mapped_column(String(32), comment="提问的账号")
    question: Mapped[str | None] = mapped_column(Text, comment="用户的原始问题")
    final_sql: Mapped[str | None] = mapped_column(Text, comment="最终执行的 SQL")
    status: Mapped[str | None] = mapped_column(String(16), comment="ok/clarify/no_data/rejected/error")
    answer_type: Mapped[str | None] = mapped_column(String(16), comment="直接回答类型：clarify/no_data")
    answer_text: Mapped[str | None] = mapped_column(Text, comment="结论摘要/直接回答原文/错误信息")
    result_json: Mapped[list | None] = mapped_column(JSON, comment="查询结果快照")
    segments_json: Mapped[list | None] = mapped_column(JSON, comment="复合问题分段作答快照")
    caliber_json: Mapped[dict | None] = mapped_column(JSON, comment="答复口径说明快照")
    row_count: Mapped[int | None] = mapped_column(Integer, comment="返回行数")
    elapsed_ms: Mapped[int | None] = mapped_column(Integer, comment="总耗时(毫秒)")
    node_timings: Mapped[dict | None] = mapped_column(JSON, comment="各节点耗时(毫秒)")
    request_id: Mapped[str | None] = mapped_column(String(32), comment="请求编号")
    feedback: Mapped[str | None] = mapped_column(String(16), comment="用户反馈：up/down")
    feedback_reason: Mapped[str | None] = mapped_column(Text, comment="反馈原因")
    feedback_at: Mapped[datetime | None] = mapped_column(DateTime, comment="反馈时间")
    created_at: Mapped[datetime] = mapped_column(DateTime, comment="提问时间")
