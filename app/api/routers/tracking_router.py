from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from app.api.dependencies import get_current_user, get_order_tracking_service
from app.entities.user import User
from app.services.order_tracking_service import (
    OrderTrackingService,
    TrackingForbidden,
    TrackingNotFound,
)

tracking_router = APIRouter()


@tracking_router.get("/api/tracking/examples")
async def tracking_examples_handler(
    service: Annotated[OrderTrackingService, Depends(get_order_tracking_service)],
    user: Annotated[User, Depends(get_current_user)],
):

    return {"examples": await service.get_examples(user)}


@tracking_router.get("/api/tracking/{order_id}")
async def tracking_detail_handler(
    order_id: str,
    service: Annotated[OrderTrackingService, Depends(get_order_tracking_service)],
    user: Annotated[User, Depends(get_current_user)],
):

    try:
        return await service.get_timeline(order_id.strip(), user)
    except TrackingNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except TrackingForbidden as e:
        raise HTTPException(status_code=403, detail=str(e))
