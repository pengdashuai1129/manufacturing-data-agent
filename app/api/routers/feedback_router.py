from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.dependencies import get_app_mysql_repository, get_current_user
from app.api.schemas.feedback_schema import FeedbackSchema
from app.entities.user import ROLE_ADMIN, User
from app.repositories.mysql.app.app_mysql_repository import AppMySQLRepository
from app.services.bad_case_service import append_bad_cases

feedback_router = APIRouter()


async def require_admin(
    user: Annotated[User, Depends(get_current_user)],
) -> User:

    if user.role != ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="只有管理员可以执行该操作")
    return user


@feedback_router.get("/api/history")
async def history_handler(
    user: Annotated[User, Depends(get_current_user)],
    repository: Annotated[AppMySQLRepository, Depends(get_app_mysql_repository)],
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
):

    history = await repository.list_query_logs(user.user_id, limit=limit)
    return {"history": history}


@feedback_router.post("/api/feedback")
async def feedback_handler(
    payload: FeedbackSchema,
    user: Annotated[User, Depends(get_current_user)],
    repository: Annotated[AppMySQLRepository, Depends(get_app_mysql_repository)],
):

    reason = (payload.reason or "").strip() or None
    ok = await repository.set_query_feedback(
        query_id=payload.query_id,
        user_id=user.user_id,
        feedback=payload.feedback,
        reason=reason,
    )
    if not ok:
        raise HTTPException(status_code=404, detail="查询记录不存在或不属于当前账号")
    return {"ok": True, "query_id": payload.query_id, "feedback": payload.feedback}


@feedback_router.get("/api/admin/bad-cases")
async def bad_cases_handler(
    admin: Annotated[User, Depends(require_admin)],
    repository: Annotated[AppMySQLRepository, Depends(get_app_mysql_repository)],
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
):

    records = await repository.list_bad_cases(limit=limit)
    return {"bad_cases": records, "count": len(records)}


@feedback_router.post("/api/admin/bad-cases/export")
async def export_bad_cases_handler(
    admin: Annotated[User, Depends(require_admin)],
    repository: Annotated[AppMySQLRepository, Depends(get_app_mysql_repository)],
):

    records = await repository.list_bad_cases(limit=1000)
    result = append_bad_cases(records)
    return {
        "ok": True,
        "appended": result["appended"],
        "skipped": result["skipped"],
        "path": "eval/bad-cases-draft.md",
        "total_bad_cases": len(records),
    }
