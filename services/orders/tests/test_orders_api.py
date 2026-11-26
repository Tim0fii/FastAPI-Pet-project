import uuid
from collections.abc import Callable

from conftest import FakeCatalog
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select

from app.models import OutboxMessage

TokenFactory = Callable[..., tuple[uuid.UUID, dict[str, str]]]


async def create_order(
    client: AsyncClient, headers: dict[str, str], items: list[tuple[uuid.UUID, int]]
) -> dict[str, object]:
    resp = await client.post(
        "/orders",
        json={"items": [{"product_id": str(p), "quantity": q} for p, q in items]},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    body: dict[str, object] = resp.json()
    return body


async def test_create_order_snapshots_prices_and_stages_event(
    client: AsyncClient, app: FastAPI, fake_catalog: FakeCatalog, make_token: TokenFactory
) -> None:
    keyboard = fake_catalog.add("Keyboard", "129.90")
    mouse = fake_catalog.add("Mouse", "25.05")
    user_id, headers = make_token()

    order = await create_order(client, headers, [(keyboard, 1), (mouse, 2)])
    assert order["status"] == "PENDING"
    assert order["user_id"] == str(user_id)
    assert order["total_amount"] == "180.00"
    assert {i["product_name"] for i in order["items"]} == {"Keyboard", "Mouse"}  # type: ignore[attr-defined]

    # Request id is forwarded to catalog.
    assert all("x-request-id" in r.headers for r in fake_catalog.requests)

    async with app.state.db.session_factory() as session:
        rows = list(await session.scalars(select(OutboxMessage)))
    assert len(rows) == 1
    assert rows[0].event_type == "OrderCreated"
    payload = rows[0].envelope["payload"]
    assert payload["order_id"] == order["id"]
    assert {i["quantity"] for i in payload["items"]} == {1, 2}


async def test_unknown_product_is_422(
    client: AsyncClient, fake_catalog: FakeCatalog, make_token: TokenFactory
) -> None:
    _, headers = make_token()
    resp = await client.post(
        "/orders",
        json={"items": [{"product_id": str(uuid.uuid4()), "quantity": 1}]},
        headers=headers,
    )
    assert resp.status_code == 422
    assert "Unknown product" in resp.json()["detail"]


async def test_catalog_failures_are_502(
    client: AsyncClient, fake_catalog: FakeCatalog, make_token: TokenFactory
) -> None:
    pid = fake_catalog.add()
    _, headers = make_token()
    body = {"items": [{"product_id": str(pid), "quantity": 1}]}
    fake_catalog.fail_with = 500
    assert (await client.post("/orders", json=body, headers=headers)).status_code == 502
    fake_catalog.fail_with = None
    fake_catalog.unreachable = True
    resp = await client.post("/orders", json=body, headers=headers)
    assert resp.status_code == 502
    assert resp.json()["detail"] == "Catalog service is unavailable"


async def test_catalog_invalid_payload_is_502(
    client: AsyncClient, fake_catalog: FakeCatalog, make_token: TokenFactory
) -> None:
    pid = fake_catalog.add()
    fake_catalog.products[str(pid)] = {"id": str(pid)}  # missing name/price
    _, headers = make_token()
    resp = await client.post(
        "/orders", json={"items": [{"product_id": str(pid), "quantity": 1}]}, headers=headers
    )
    assert resp.status_code == 502


async def test_order_validation(client: AsyncClient, make_token: TokenFactory) -> None:
    _, headers = make_token()
    assert (await client.post("/orders", json={"items": []}, headers=headers)).status_code == 422
    bad_qty = {"items": [{"product_id": str(uuid.uuid4()), "quantity": 0}]}
    assert (await client.post("/orders", json=bad_qty, headers=headers)).status_code == 422
    assert (await client.post("/orders", json=bad_qty)).status_code == 401


async def test_order_visibility(
    client: AsyncClient, fake_catalog: FakeCatalog, make_token: TokenFactory
) -> None:
    pid = fake_catalog.add()
    _, alice = make_token()
    _, bob = make_token()
    _, admin = make_token("admin")
    order = await create_order(client, alice, [(pid, 1)])
    url = f"/orders/{order['id']}"
    assert (await client.get(url, headers=alice)).status_code == 200
    assert (await client.get(url, headers=bob)).status_code == 404
    assert (await client.get(url, headers=admin)).status_code == 200
    assert (await client.get(f"/orders/{uuid.uuid4()}", headers=alice)).status_code == 404


async def test_list_orders_scoping_and_pagination(
    client: AsyncClient, fake_catalog: FakeCatalog, make_token: TokenFactory
) -> None:
    pid = fake_catalog.add()
    alice_id, alice = make_token()
    _, bob = make_token()
    _, admin = make_token("admin")
    for _ in range(3):
        await create_order(client, alice, [(pid, 1)])

    mine = (await client.get("/orders", headers=alice, params={"limit": 2})).json()
    assert mine["total"] == 3
    assert len(mine["items"]) == 2
    explicit = await client.get("/orders", headers=alice, params={"user_id": str(alice_id)})
    assert explicit.json()["total"] == 3

    assert (await client.get("/orders", headers=bob)).json()["total"] == 0
    forbidden = await client.get("/orders", headers=bob, params={"user_id": str(alice_id)})
    assert forbidden.status_code == 403
    as_admin = await client.get("/orders", headers=admin, params={"user_id": str(alice_id)})
    assert as_admin.json()["total"] == 3
