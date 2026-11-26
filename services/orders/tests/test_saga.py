import asyncio
import uuid
from collections.abc import Callable
from decimal import Decimal

import pytest
from conftest import FakeCatalog
from fastapi import FastAPI
from sqlalchemy import select

from app.handlers import handle_stock_rejected, handle_stock_reserved
from app.models import Order, OrderItem, OutboxMessage
from shop_common.events import EventEnvelope
from shop_common.pytest_plugin import AwsResources

TokenFactory = Callable[..., tuple[uuid.UUID, dict[str, str]]]


async def make_order(app: FastAPI, status: str = "PENDING") -> Order:
    async with app.state.db.session_factory() as session:
        order = Order(user_id=uuid.uuid4(), status=status, total_amount=Decimal("20.00"))
        order.items.append(
            OrderItem(
                product_id=uuid.uuid4(), product_name="W", unit_price=Decimal("10"), quantity=2
            )
        )
        session.add(order)
        await session.commit()
        return order


async def reload(app: FastAPI, order_id: uuid.UUID) -> Order:
    async with app.state.db.session_factory() as session:
        order = await session.get(Order, order_id)
        assert order is not None
        return order


def envelope(event_type: str, **payload: object) -> EventEnvelope:
    return EventEnvelope(
        event_type=event_type,
        producer="catalog",
        payload={k: str(v) for k, v in payload.items()},
    )


async def run(app: FastAPI, handler: object, env: EventEnvelope) -> None:
    async with app.state.db.session_factory() as session, session.begin():
        await handler(session, env)  # type: ignore[operator]


async def test_stock_reserved_confirms_and_publishes(app: FastAPI) -> None:
    order = await make_order(app)
    await run(app, handle_stock_reserved, envelope("StockReserved", order_id=order.id))
    assert (await reload(app, order.id)).status == "CONFIRMED"
    async with app.state.db.session_factory() as session:
        row = await session.scalar(select(OutboxMessage))
    assert row is not None
    assert row.event_type == "OrderStatusChanged"
    assert row.envelope["payload"]["status"] == "CONFIRMED"
    assert row.envelope["payload"]["total_amount"] == "20.00"


async def test_stock_rejected_cancels_with_reason(app: FastAPI) -> None:
    order = await make_order(app)
    await run(
        app,
        handle_stock_rejected,
        envelope("StockRejected", order_id=order.id, reason="insufficient stock"),
    )
    reloaded = await reload(app, order.id)
    assert reloaded.status == "CANCELLED"
    assert reloaded.status_reason == "insufficient stock"


async def test_terminal_orders_are_not_transitioned_again(app: FastAPI) -> None:
    order = await make_order(app, status="CANCELLED")
    await run(app, handle_stock_reserved, envelope("StockReserved", order_id=order.id))
    assert (await reload(app, order.id)).status == "CANCELLED"
    async with app.state.db.session_factory() as session:
        assert await session.scalar(select(OutboxMessage)) is None


async def test_unknown_order_raises_for_retry(app: FastAPI) -> None:
    with pytest.raises(LookupError):
        await run(app, handle_stock_reserved, envelope("StockReserved", order_id=uuid.uuid4()))


async def test_saga_round_trip_through_localstack(
    client: object,
    app: FastAPI,
    aws: AwsResources,
    fake_catalog: FakeCatalog,
    make_token: TokenFactory,
) -> None:
    """POST /orders -> OrderCreated on SNS; StockReserved on SNS -> CONFIRMED +
    OrderStatusChanged on SNS."""
    from httpx import AsyncClient

    assert isinstance(client, AsyncClient)
    pid = fake_catalog.add(price="5.00")
    _, headers = make_token()
    resp = await client.post(
        "/orders", json={"items": [{"product_id": str(pid), "quantity": 2}]}, headers=headers
    )
    order_id = resp.json()["id"]

    created = await aws.wait_for_event(
        "tap-order-events",
        lambda e: e["event_type"] == "OrderCreated" and e["payload"]["order_id"] == order_id,
    )
    assert created["payload"]["items"][0]["quantity"] == 2

    reserved = envelope("StockReserved", order_id=order_id).model_dump(mode="json")
    await asyncio.to_thread(aws.publish, "stock-events", reserved)
    changed = await aws.wait_for_event(
        "tap-order-events",
        lambda e: e["event_type"] == "OrderStatusChanged" and e["payload"]["order_id"] == order_id,
    )
    assert changed["payload"]["status"] == "CONFIRMED"
    status = (await client.get(f"/orders/{order_id}", headers=headers)).json()["status"]
    assert status == "CONFIRMED"
