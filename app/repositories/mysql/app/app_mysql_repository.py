
from datetime import datetime
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.entities.user import User
from app.models.data_change_log import DataChangeLogMySQL
from app.models.query_log import QueryLogMySQL
from app.models.sys_session import SysSessionMySQL
from app.models.sys_user import SysUserMySQL
from app.repositories.mysql.app.mappers.user_mapper import UserMapper


class AppMySQLRepository:

    def __init__(self, session: AsyncSession):
        self.session = session


    async def get_user_by_username(self, username: str) -> User | None:

        stmt = select(SysUserMySQL).where(SysUserMySQL.username == username)
        result = await self.session.execute(stmt)
        model = result.scalars().first()
        return UserMapper.to_entity(model) if model else None

    async def get_user_by_id(self, user_id: str) -> User | None:

        model: SysUserMySQL | None = await self.session.get(SysUserMySQL, user_id)
        return UserMapper.to_entity(model) if model else None

    async def list_users(self) -> list[User]:

        result = await self.session.execute(select(SysUserMySQL).order_by(SysUserMySQL.user_id))
        return [UserMapper.to_entity(model) for model in result.scalars().all()]

    def add_user(self, user: User, created_at: datetime):

        self.session.add(UserMapper.to_model(user, created_at))


    def add_session(self, token: str, user_id: str, created_at: datetime, expires_at: datetime):

        self.session.add(
            SysSessionMySQL(
                token=token,
                user_id=user_id,
                created_at=created_at,
                expires_at=expires_at,
            )
        )

    async def get_valid_session(self, token: str, now: datetime) -> SysSessionMySQL | None:

        stmt = select(SysSessionMySQL).where(
            SysSessionMySQL.token == token,
            SysSessionMySQL.expires_at > now,
        )
        result = await self.session.execute(stmt)
        return result.scalars().first()

    async def delete_session(self, token: str):

        await self.session.execute(
            delete(SysSessionMySQL)
            .where(SysSessionMySQL.token == token)
            .execution_options(synchronize_session=False)
        )

    async def delete_expired_sessions(self, now: datetime):

        await self.session.execute(
            delete(SysSessionMySQL)
            .where(SysSessionMySQL.expires_at <= now)
            .execution_options(synchronize_session=False)
        )


    def add_query_log(
        self,
        user_id: str | None,
        question: str | None,
        final_sql: str | None,
        status: str,
        row_count: int | None,
        elapsed_ms: int | None,
        request_id: str | None,
        created_at: datetime,
    ):

        self.session.add(
            QueryLogMySQL(
                user_id=user_id,
                question=question,
                final_sql=final_sql,
                status=status,
                row_count=row_count,
                elapsed_ms=elapsed_ms,
                request_id=request_id,
                created_at=created_at,
            )
        )

    async def create_query_log(
        self,
        user_id: str | None,
        question: str | None,
        created_at: datetime,
    ) -> int:

        row = QueryLogMySQL(
            user_id=user_id,
            question=question,
            status="running",
            created_at=created_at,
        )
        self.session.add(row)
        await self.session.flush()
        await self.session.commit()
        return row.id

    async def finalize_query_log(
        self,
        log_id: int,
        final_sql: str | None,
        status: str,
        answer_type: str | None,
        answer_text: str | None,
        result_json: list | None,
        row_count: int | None,
        elapsed_ms: int | None,
        node_timings: dict[str, int] | None,
        request_id: str | None,
        segments_json: list | None = None,
        caliber_json: dict | None = None,
    ):

        await self.session.execute(
            update(QueryLogMySQL)
            .where(QueryLogMySQL.id == log_id)
            .values(
                final_sql=final_sql,
                status=status,
                answer_type=answer_type,
                answer_text=answer_text,
                result_json=result_json,
                segments_json=segments_json,
                caliber_json=caliber_json,
                row_count=row_count,
                elapsed_ms=elapsed_ms,
                node_timings=node_timings,
                request_id=request_id,
            )
            .execution_options(synchronize_session=False)
        )
        await self.session.commit()

    @staticmethod
    def _query_log_to_dict(row: QueryLogMySQL) -> dict[str, Any]:
        return {
            "id": row.id,
            "user_id": row.user_id,
            "question": row.question,
            "final_sql": row.final_sql,
            "status": row.status,
            "answer_type": row.answer_type,
            "answer_text": row.answer_text,
            "result_json": row.result_json,
            "segments_json": row.segments_json,
            "caliber_json": row.caliber_json,
            "row_count": row.row_count,
            "elapsed_ms": row.elapsed_ms,
            "node_timings": row.node_timings,
            "feedback": row.feedback,
            "feedback_reason": row.feedback_reason,
            "feedback_at": row.feedback_at.isoformat() if row.feedback_at else None,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }

    async def list_query_logs(self, user_id: str, limit: int = 20) -> list[dict[str, Any]]:

        stmt = (
            select(QueryLogMySQL)
            .where(QueryLogMySQL.user_id == user_id)
            .order_by(QueryLogMySQL.created_at.desc(), QueryLogMySQL.id.desc())
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return [self._query_log_to_dict(row) for row in result.scalars().all()]

    async def set_query_feedback(
        self,
        query_id: int,
        user_id: str,
        feedback: str,
        reason: str | None,
    ) -> bool:

        stmt = select(QueryLogMySQL).where(
            QueryLogMySQL.id == query_id,
            QueryLogMySQL.user_id == user_id,
        )
        result = await self.session.execute(stmt)
        row = result.scalars().first()
        if row is None:
            return False
        row.feedback = feedback
        row.feedback_reason = reason
        row.feedback_at = datetime.now()
        await self.session.commit()
        return True

    async def list_bad_cases(self, limit: int = 200) -> list[dict[str, Any]]:

        stmt = (
            select(QueryLogMySQL)
            .where(QueryLogMySQL.feedback == "down")
            .order_by(QueryLogMySQL.feedback_at.desc(), QueryLogMySQL.id.desc())
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return [self._query_log_to_dict(row) for row in result.scalars().all()]

    def add_change_log(
        self,
        table_name: str,
        pk_value: str,
        action: str,
        before: dict[str, Any] | None,
        after: dict[str, Any] | None,
        user_id: str | None,
        created_at: datetime,
    ):

        self.session.add(
            DataChangeLogMySQL(
                table_name=table_name,
                pk_value=pk_value,
                action=action,
                before_json=before,
                after_json=after,
                user_id=user_id,
                created_at=created_at,
            )
        )
