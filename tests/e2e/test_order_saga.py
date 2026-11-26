import asyncio
import json
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import boto3
import httpx
from conftest import AWS_ENDPOINT, eventually


async def place_order(
    http: httpx.AsyncClient, headers: dict[str, str], product_id: str, quantity: int
) -> dict[str, Any]:
    resp = await http.post(
        "/orders",
        json={"items": [{"product_id": product_id, "quantity": quantity}]},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    order: dict[str, Any] = resp.json()
    assert order["status"] == "PENDING"
    return order


async def wait_for_status(
    http: httpx.AsyncClient, headers: dict[str, str], order_id: str, status: str
) -> dict[str, Any]:
    async def check() -> dict[str, Any] | None:
        order: dict[str, Any] = (await http.get(f"/orders/{order_id}", headers=headers)).json()
        return order if order["status"] == status else None

    result: dict[str, Any] = await eventually(check)
    return result


async def notifications_for(
    http: httpx.AsyncClient, headers: dict[str, str], order_id: str
) -> list[dict[str, Any]]:
    page = (await http.get("/notifications", headers=headers)).json()
    return [n for n in page["items"] if n["order_id"] == order_id]


async def test_happy_path_register_login_order_confirmed_notified(
    http: httpx.AsyncClient,
    customer: dict[str, str],
    create_product: Callable[..., Awaitable[dict[str, Any]]],
) -> None:
    me = await http.get("/users/me", headers=customer)
    assert me.status_code == 200
    user_id = me.json()["id"]

    product = await create_product(stock=5, price="10.50")
    order = await place_order(http, customer, product["id"], 2)
    assert order["total_amount"] == "21.00"

    confirmed = await wait_for_status(http, customer, order["id"], "CONFIRMED")
    assert confirmed["user_id"] == user_id

    notes = await eventually(lambda: notifications_for(http, customer, order["id"]))
    assert len(notes) == 1
    assert "confirmed" in notes[0]["subject"]

    stock = (await http.get(f"/products/{product['id']}")).json()["stock"]
    assert stock == 3

    listed = (await http.get("/orders", headers=customer)).json()
    assert order["id"] in {o["id"] for o in listed["items"]}


async def test_insufficient_stock_order_is_cancelled(
    http: httpx.AsyncClient,
    customer: dict[str, str],
    create_product: Callable[..., Awaitable[dict[str, Any]]],
) -> None:
    product = await create_product(stock=1)
    order = await place_order(http, customer, product["id"], 3)

    cancelled = await wait_for_status(http, customer, order["id"], "CANCELLED")
    assert "insufficient stock" in cancelled["status_reason"]

    notes = await eventually(lambda: notifications_for(http, customer, order["id"]))
    assert "cancelled" in notes[0]["subject"]
    # Nothing was reserved.
    assert (await http.get(f"/products/{product['id']}")).json()["stock"] == 1


async def test_duplicate_event_delivery_creates_no_duplicates(
    http: httpx.AsyncClient,
    customer: dict[str, str],
) -> None:
    """Deliver the same OrderStatusChanged event twice to the notifications queue."""
    user_id = (await http.get("/users/me", headers=customer)).json()["id"]
    order_id = str(uuid.uuid4())
    envelope = {
        "event_id": str(uuid.uuid4()),
        "event_type": "OrderStatusChanged",
        "occurred_at": "2026-01-01T00:00:00Z",
        "producer": "e2e",
        "payload": {
            "order_id": order_id,
            "user_id": user_id,
            "status": "CONFIRMED",
            "total_amount": "1.00",
        },
    }
    sqs = boto3.client(
        "sqs",
        endpoint_url=AWS_ENDPOINT,
        region_name="us-east-1",
        aws_access_key_id="test",
        aws_secret_access_key="test",
    )
    queue_url = sqs.get_queue_url(QueueName="notifications-order-events")["QueueUrl"]
    for _ in range(2):
        await asyncio.to_thread(
            sqs.send_message, QueueUrl=queue_url, MessageBody=json.dumps(envelope)
        )

    notes = await eventually(lambda: notifications_for(http, customer, order_id))
    await asyncio.sleep(3)  # leave time for the duplicate to be (not) processed
    notes = await notifications_for(http, customer, order_id)
    assert len(notes) == 1
