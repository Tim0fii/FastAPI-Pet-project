import uuid
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query, Request, status
from sqlalchemy import func, select

from app.catalog_client import CatalogClient
from app.models import Order, OrderItem, OutboxMessage
from app.schemas import OrderCreate, OrderOut
from shop_common.auth import AuthUser
from shop_common.db import SessionDep
from shop_common.errors import ForbiddenError, NotFoundError
from shop_common.events import EventType, OrderCreated, OrderItemPayload, Topic
from shop_common.logging import get_logger
from shop_common.outbox import add_outbox_event
from shop_common.pagination import Page, PageDep

log = get_logger(__name__)
router = APIRouter(prefix="/orders", tags=["orders"])


@router.post("", response_model=OrderOut, status_code=status.HTTP_201_CREATED)
async def create_order(
    body: OrderCreate, request: Request, session: SessionDep, user: AuthUser
) -> Order:
    catalog: CatalogClient = request.app.state.catalog
    product_ids = sorted({item.product_id for item in body.items})
    products = await catalog.get_products(product_ids)

    order = Order(user_id=user.id, status="PENDING", total_amount=Decimal("0.00"))
    total = Decimal("0.00")
    for line in body.items:
        product = products[line.product_id]
        order.items.append(
            OrderItem(
                product_id=product.id,
                product_name=product.name,
                unit_price=product.price,
                quantity=line.quantity,
            )
        )
        total += product.price * line.quantity
    order.total_amount = total
    session.add(order)
    await session.flush()  # assigns order.id

    # Same transaction as the order: the event is published iff the order exists.
    add_outbox_event(
        session,
        OutboxMessage,
        topic=Topic.ORDER_EVENTS,
        event_type=EventType.ORDER_CREATED,
        payload=OrderCreated(
            order_id=order.id,
            user_id=user.id,
            items=[
                OrderItemPayload(product_id=i.product_id, quantity=i.quantity) for i in body.items
            ],
        ),
        producer="orders",
    )
    await session.commit()
    await session.refresh(order)
    log.info("order_created", order_id=str(order.id), total=str(total))
    return order


@router.get("/{order_id}", response_model=OrderOut)
async def get_order(order_id: uuid.UUID, session: SessionDep, user: AuthUser) -> Order:
    order = await session.get(Order, order_id)
    # 404 (not 403) for other users' orders: do not reveal that the id exists.
    if order is None or (order.user_id != user.id and not user.is_admin):
        raise NotFoundError("Order not found")
    return order


@router.get("", response_model=Page[OrderOut])
async def list_orders(
    session: SessionDep,
    user: AuthUser,
    page: PageDep,
    user_id: Annotated[uuid.UUID | None, Query(description="Defaults to the caller")] = None,
) -> Page[OrderOut]:
    target = user_id or user.id
    if target != user.id and not user.is_admin:
        raise ForbiddenError("You can only list your own orders")
    total = await session.scalar(
        select(func.count()).select_from(Order).where(Order.user_id == target)
    )
    rows = await session.scalars(
        select(Order)
        .where(Order.user_id == target)
        .order_by(Order.created_at.desc(), Order.id)
        .limit(page.limit)
        .offset(page.offset)
    )
    return Page(
        items=[OrderOut.model_validate(o) for o in rows],
        total=total or 0,
        limit=page.limit,
        offset=page.offset,
    )
