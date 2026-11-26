"""Stock reservation saga step: unit-level handler tests + LocalStack round trips."""

import asyncio
import uuid
from decimal import Decimal

from fastapi import FastAPI
from sqlalchemy import func, select

from app.handlers import handle_order_created
from app.models import OutboxMessage, ProcessedEvent, Product, Reservation
from shop_common.events import EventEnvelope
from shop_common.messaging import SqsConsumer
from shop_common.pytest_plugin import AwsResources


async def add_product(app: FastAPI, stock: int, sku: str | None = None) -> uuid.UUID:
    async with app.state.db.session_factory() as session:
        product = Product(
            sku=sku or f"SKU-{uuid.uuid4().hex[:8]}",
            name="Widget",
            description="",
            price=Decimal("10.00"),
            stock=stock,
        )
        session.add(product)
        await session.commit()
        return product.id


async def get_stock(app: FastAPI, product_id: uuid.UUID) -> int:
    async with app.state.db.session_factory() as session:
        product = await session.get(Product, product_id)
        assert product is not None
        return product.stock


def order_created(items: list[tuple[uuid.UUID, int]]) -> EventEnvelope:
    return EventEnvelope(
        event_type="OrderCreated",
        producer="orders",
        payload={
            "order_id": str(uuid.uuid4()),
            "user_id": str(uuid.uuid4()),
            "items": [{"product_id": str(p), "quantity": q} for p, q in items],
        },
    )


async def run_handler(app: FastAPI, envelope: EventEnvelope) -> None:
    async with app.state.db.session_factory() as session, session.begin():
        await handle_order_created(session, envelope)


async def outbox_types(app: FastAPI) -> list[str]:
    async with app.state.db.session_factory() as session:
        return list(await session.scalars(select(OutboxMessage.event_type)))


async def test_reserves_all_lines_and_merges_duplicates(app: FastAPI) -> None:
    a, b = await add_product(app, 5), await add_product(app, 5)
    await run_handler(app, order_created([(a, 2), (b, 1), (a, 1)]))
    assert await get_stock(app, a) == 2
    assert await get_stock(app, b) == 4
    async with app.state.db.session_factory() as session:
        reservations = {
            r.product_id: r.quantity for r in await session.scalars(select(Reservation))
        }
    assert reservations == {a: 3, b: 1}
    assert "StockReserved" in await outbox_types(app)


async def test_insufficient_stock_rejects_without_side_effects(app: FastAPI) -> None:
    a, b = await add_product(app, 5), await add_product(app, 1)
    await run_handler(app, order_created([(a, 1), (b, 2)]))
    assert await get_stock(app, a) == 5  # all-or-nothing
    assert await get_stock(app, b) == 1
    async with app.state.db.session_factory() as session:
        row = await session.scalar(select(OutboxMessage))
    assert row is not None
    assert row.event_type == "StockRejected"
    assert "insufficient stock" in row.envelope["payload"]["reason"]


async def test_unknown_product_rejects(app: FastAPI) -> None:
    await run_handler(app, order_created([(uuid.uuid4(), 1)]))
    assert await outbox_types(app) == ["StockRejected"]


async def test_duplicate_event_is_processed_once(app: FastAPI) -> None:
    a = await add_product(app, 5)
    consumer = SqsConsumer(
        client=None,  # type: ignore[arg-type]  # dispatch() does not touch SQS
        queue_url="local/test",
        session_factory=app.state.db.session_factory,
        processed_model=ProcessedEvent,
        handlers={"OrderCreated": handle_order_created},
    )
    envelope = order_created([(a, 2)])
    assert await consumer.dispatch(envelope) is True
    assert await consumer.dispatch(envelope) is False
    assert await get_stock(app, a) == 3


async def test_concurrent_orders_never_oversell(app: FastAPI) -> None:
    a = await add_product(app, 3)
    envelopes = [order_created([(a, 1)]) for _ in range(6)]
    await asyncio.gather(*(run_handler(app, e) for e in envelopes))
    assert await get_stock(app, a) == 0
    types = await outbox_types(app)
    assert types.count("StockReserved") == 3
    assert types.count("StockRejected") == 3


async def test_end_to_end_through_localstack(app: FastAPI, aws: AwsResources) -> None:
    """OrderCreated on SNS -> catalog consumer -> outbox relay -> StockReserved on SNS."""
    a = await add_product(app, 4)
    envelope = order_created([(a, 3)])
    order_id = envelope.payload["order_id"]
    await asyncio.to_thread(aws.publish, "order-events", envelope.model_dump(mode="json"))

    event = await aws.wait_for_event(
        "tap-stock-events", lambda e: e["payload"].get("order_id") == order_id
    )
    assert event["event_type"] == "StockReserved"
    assert event["producer"] == "catalog"
    assert await get_stock(app, a) == 1

    # The same message delivered again (at-least-once) must not reserve twice.
    await asyncio.to_thread(aws.send, "catalog-order-events", envelope.model_dump(mode="json"))
    await asyncio.sleep(3)  # give the consumer time to (not) act on the duplicate
    assert await get_stock(app, a) == 1
    async with app.state.db.session_factory() as session:
        reserved = await session.scalar(
            select(func.count())
            .select_from(OutboxMessage)
            .where(OutboxMessage.event_type == "StockReserved")
        )
    assert reserved == 1
