import asyncio
import uuid
from collections.abc import Callable

from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import func, select

from app.handlers import handle_order_status_changed, render
from app.models import Notification, ProcessedEvent
from shop_common.events import EventEnvelope, OrderStatusChanged
from shop_common.messaging import SqsConsumer
from shop_common.pytest_plugin import AwsResources

TokenFactory = Callable[..., tuple[uuid.UUID, dict[str, str]]]


def status_changed(user_id: uuid.UUID, status: str = "CONFIRMED", **extra: str) -> EventEnvelope:
    return EventEnvelope(
        event_type="OrderStatusChanged",
        producer="orders",
        payload={
            "order_id": str(uuid.uuid4()),
            "user_id": str(user_id),
            "status": status,
            "total_amount": "42.00",
            **extra,
        },
    )


def consumer(app: FastAPI) -> SqsConsumer:
    return SqsConsumer(
        client=None,  # type: ignore[arg-type]  # dispatch() does not touch SQS
        queue_url="local/test",
        session_factory=app.state.db.session_factory,
        processed_model=ProcessedEvent,
        handlers={"OrderStatusChanged": handle_order_status_changed},
    )


async def count(app: FastAPI, user_id: uuid.UUID) -> int:
    async with app.state.db.session_factory() as session:
        n = await session.scalar(
            select(func.count()).select_from(Notification).where(Notification.user_id == user_id)
        )
        return n or 0


def test_render_messages() -> None:
    base = {"order_id": uuid.uuid4(), "user_id": uuid.uuid4(), "total_amount": "1.00"}
    confirmed = render(OrderStatusChanged.model_validate({**base, "status": "CONFIRMED"}))
    assert "confirmed" in confirmed[0]
    cancelled = render(
        OrderStatusChanged.model_validate({**base, "status": "CANCELLED", "reason": "no stock"})
    )
    assert "no stock" in cancelled[1]
    pending = render(OrderStatusChanged.model_validate({**base, "status": "PENDING"}))
    assert "PENDING" in pending[1]


async def test_duplicate_delivery_creates_one_notification(app: FastAPI) -> None:
    user = uuid.uuid4()
    event = status_changed(user)
    c = consumer(app)
    assert await c.dispatch(event) is True
    assert await c.dispatch(event) is False
    assert await count(app, user) == 1


async def test_unknown_event_types_are_ignored(app: FastAPI) -> None:
    other = EventEnvelope(event_type="SomethingElse", producer="x", payload={})
    assert await consumer(app).dispatch(other) is False


async def test_list_notifications_scoping(
    client: AsyncClient, app: FastAPI, make_token: TokenFactory
) -> None:
    alice_id, alice = make_token()
    _, bob = make_token()
    _, admin = make_token("admin")
    c = consumer(app)
    for status in ("CONFIRMED", "CANCELLED", "CONFIRMED"):
        await c.dispatch(status_changed(alice_id, status))

    page = (await client.get("/notifications", headers=alice, params={"limit": 2})).json()
    assert page["total"] == 3
    assert len(page["items"]) == 2
    assert page["items"][0]["channel"] == "email"
    assert (await client.get("/notifications", headers=bob)).json()["total"] == 0
    query = {"user_id": str(alice_id)}
    assert (await client.get("/notifications", headers=bob, params=query)).status_code == 403
    admin_view = await client.get("/notifications", headers=admin, params=query)
    assert admin_view.json()["total"] == 3
    assert (await client.get("/notifications")).status_code == 401


async def test_consumes_from_localstack_idempotently(app: FastAPI, aws: AwsResources) -> None:
    user = uuid.uuid4()
    event = status_changed(user).model_dump(mode="json")
    await asyncio.to_thread(aws.publish, "order-events", event)
    for _ in range(100):
        if await count(app, user) == 1:
            break
        await asyncio.sleep(0.1)
    assert await count(app, user) == 1

    # Redelivery of the very same event (same event_id) must be a no-op.
    await asyncio.to_thread(aws.send, "notifications-order-events", event)
    await asyncio.sleep(3)
    assert await count(app, user) == 1


async def test_poison_message_goes_to_dlq(app: FastAPI, aws: AwsResources) -> None:
    await asyncio.to_thread(
        aws.client("sqs").send_message,
        QueueUrl=aws.queues["notifications-order-events"],
        MessageBody="this is not json",
    )
    dlq = aws.queues["notifications-order-events-dlq"]

    def dlq_depth() -> int:
        attrs = aws.client("sqs").get_queue_attributes(
            QueueUrl=dlq, AttributeNames=["ApproximateNumberOfMessages"]
        )
        return int(attrs["Attributes"]["ApproximateNumberOfMessages"])

    # maxReceiveCount=3 with 2s/4s backoff between attempts.
    for _ in range(60):
        if await asyncio.to_thread(dlq_depth) >= 1:
            break
        await asyncio.sleep(0.5)
    assert await asyncio.to_thread(dlq_depth) >= 1
