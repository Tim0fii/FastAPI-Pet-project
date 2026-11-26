"""Saga steps on the orders side: react to the catalog's stock decision."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Order, OutboxMessage
from shop_common.events import (
    EventEnvelope,
    EventType,
    OrderStatus,
    OrderStatusChanged,
    StockRejected,
    StockReserved,
    Topic,
)
from shop_common.logging import get_logger
from shop_common.outbox import add_outbox_event

log = get_logger(__name__)


async def _transition(
    session: AsyncSession, order_id: object, status: OrderStatus, reason: str | None
) -> None:
    order = await session.scalar(select(Order).where(Order.id == order_id).with_for_update())
    if order is None:
        # Raising makes SQS retry; persistent failures end up in the DLQ for inspection.
        raise LookupError(f"order {order_id} not found")
    if order.status != "PENDING":
        log.warning(
            "order_transition_ignored",
            order_id=str(order.id),
            current=order.status,
            requested=status,
        )
        return
    order.status = status
    order.status_reason = reason
    add_outbox_event(
        session,
        OutboxMessage,
        topic=Topic.ORDER_EVENTS,
        event_type=EventType.ORDER_STATUS_CHANGED,
        payload=OrderStatusChanged(
            order_id=order.id,
            user_id=order.user_id,
            status=status,
            total_amount=order.total_amount,
            reason=reason,
        ),
        producer="orders",
    )
    log.info("order_status_changed", order_id=str(order.id), status=status)


async def handle_stock_reserved(session: AsyncSession, envelope: EventEnvelope) -> None:
    event = StockReserved.model_validate(envelope.payload)
    await _transition(session, event.order_id, "CONFIRMED", None)


async def handle_stock_rejected(session: AsyncSession, envelope: EventEnvelope) -> None:
    event = StockRejected.model_validate(envelope.payload)
    await _transition(session, event.order_id, "CANCELLED", event.reason)
