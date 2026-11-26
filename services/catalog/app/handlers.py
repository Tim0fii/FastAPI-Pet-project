"""Saga step: reserve stock for a new order (all-or-nothing)."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import OutboxMessage, Product, Reservation
from shop_common.events import (
    EventEnvelope,
    EventType,
    OrderCreated,
    StockRejected,
    StockReserved,
    Topic,
)
from shop_common.logging import get_logger
from shop_common.outbox import add_outbox_event

log = get_logger(__name__)


async def handle_order_created(session: AsyncSession, envelope: EventEnvelope) -> None:
    event = OrderCreated.model_validate(envelope.payload)

    # Merge duplicate lines for the same product.
    wanted: dict[str, int] = {}
    for item in event.items:
        wanted[str(item.product_id)] = wanted.get(str(item.product_id), 0) + item.quantity

    # Lock rows in a deterministic order so concurrent reservations cannot deadlock.
    ids = sorted({item.product_id for item in event.items})
    products = {
        str(p.id): p
        for p in await session.scalars(
            select(Product).where(Product.id.in_(ids)).order_by(Product.id).with_for_update()
        )
    }

    problems: list[str] = []
    for product_id, quantity in wanted.items():
        product = products.get(product_id)
        if product is None:
            problems.append(f"product {product_id} not found")
        elif product.stock < quantity:
            problems.append(
                f"insufficient stock for {product.sku}: requested {quantity}, "
                f"available {product.stock}"
            )

    if problems:
        reason = "; ".join(problems)
        add_outbox_event(
            session,
            OutboxMessage,
            topic=Topic.STOCK_EVENTS,
            event_type=EventType.STOCK_REJECTED,
            payload=StockRejected(order_id=event.order_id, reason=reason),
            producer="catalog",
        )
        log.info("stock_rejected", order_id=str(event.order_id), reason=reason)
        return

    for product_id, quantity in wanted.items():
        product = products[product_id]
        product.stock -= quantity
        session.add(Reservation(order_id=event.order_id, product_id=product.id, quantity=quantity))
    add_outbox_event(
        session,
        OutboxMessage,
        topic=Topic.STOCK_EVENTS,
        event_type=EventType.STOCK_RESERVED,
        payload=StockReserved(order_id=event.order_id),
        producer="catalog",
    )
    log.info("stock_reserved", order_id=str(event.order_id), lines=len(wanted))
