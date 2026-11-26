import uuid
from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import func, select

from app.models import Notification
from app.schemas import NotificationOut
from shop_common.auth import AuthUser
from shop_common.db import SessionDep
from shop_common.errors import ForbiddenError
from shop_common.pagination import Page, PageDep

router = APIRouter(prefix="/notifications", tags=["notifications"])


@router.get("", response_model=Page[NotificationOut])
async def list_notifications(
    session: SessionDep,
    user: AuthUser,
    page: PageDep,
    user_id: Annotated[uuid.UUID | None, Query(description="Defaults to the caller")] = None,
) -> Page[NotificationOut]:
    target = user_id or user.id
    if target != user.id and not user.is_admin:
        raise ForbiddenError("You can only list your own notifications")
    total = await session.scalar(
        select(func.count()).select_from(Notification).where(Notification.user_id == target)
    )
    rows = await session.scalars(
        select(Notification)
        .where(Notification.user_id == target)
        .order_by(Notification.created_at.desc(), Notification.id)
        .limit(page.limit)
        .offset(page.offset)
    )
    return Page(
        items=[NotificationOut.model_validate(n) for n in rows],
        total=total or 0,
        limit=page.limit,
        offset=page.offset,
    )
