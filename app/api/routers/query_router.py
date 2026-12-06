
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from starlette.responses import StreamingResponse

from app.api.dependencies import get_current_user, get_dw_mysql_repository, get_query_service
from app.api.schemas.query_schema import QuerySchema
from app.entities.user import User
from app.repositories.mysql.dw.dw_mysql_repository import DWMySQLRepository
from app.services.query_service import QueryService
from app.services.watermark_service import get_watermark

query_router = APIRouter()


@query_router.get("/api/data-watermark")
async def data_watermark_handler(
    dw_mysql_repository: Annotated[
        DWMySQLRepository, Depends(get_dw_mysql_repository)
    ],
    user: Annotated[User, Depends(get_current_user)],
):

    watermark = await get_watermark(dw_mysql_repository)
    if watermark is None:
        raise HTTPException(status_code=503, detail="数据水位暂时无法计算")
    return watermark


@query_router.post("/api/query")
async def query_handler(
    query: QuerySchema,
    query_service: Annotated[QueryService, Depends(get_query_service)],
    user: Annotated[User, Depends(get_current_user)],
):

    return StreamingResponse(
        query_service.query(query.query, user, history=query.history),
        media_type="text/event-stream",
    )
