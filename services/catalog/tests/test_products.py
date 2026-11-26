import uuid
from collections.abc import Callable
from typing import Any

from httpx import AsyncClient

TokenFactory = Callable[..., tuple[uuid.UUID, dict[str, str]]]


def product(**overrides: Any) -> dict[str, Any]:
    return {
        "sku": f"SKU-{uuid.uuid4().hex[:8]}",
        "name": "Mechanical keyboard",
        "description": "Tactile switches",
        "price": "129.90",
        "stock": 10,
        **overrides,
    }


async def test_admin_creates_and_anyone_reads(
    client: AsyncClient, make_token: TokenFactory
) -> None:
    _, admin = make_token("admin")
    created = await client.post("/products", json=product(), headers=admin)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["price"] == "129.90"
    assert body["stock"] == 10

    fetched = await client.get(f"/products/{body['id']}")
    assert fetched.status_code == 200
    assert fetched.json() == body


async def test_create_requires_admin(client: AsyncClient, make_token: TokenFactory) -> None:
    assert (await client.post("/products", json=product())).status_code == 401
    _, user = make_token("user")
    resp = await client.post("/products", json=product(), headers=user)
    assert resp.status_code == 403
    assert resp.json()["detail"] == "Admin role required"


async def test_duplicate_sku_conflicts(client: AsyncClient, make_token: TokenFactory) -> None:
    _, admin = make_token("admin")
    payload = product(sku="DUP-1")
    assert (await client.post("/products", json=payload, headers=admin)).status_code == 201
    resp = await client.post("/products", json=payload, headers=admin)
    assert resp.status_code == 409


async def test_validation(client: AsyncClient, make_token: TokenFactory) -> None:
    _, admin = make_token("admin")
    bad = product(price="-1", stock=-5, sku="has spaces", extra="nope")
    resp = await client.post("/products", json=bad, headers=admin)
    assert resp.status_code == 422
    fields = {e["loc"][-1] for e in resp.json()["errors"]}
    assert {"price", "stock", "sku", "extra"} <= fields


async def test_get_unknown_product(client: AsyncClient) -> None:
    resp = await client.get(f"/products/{uuid.uuid4()}")
    assert resp.status_code == 404
    assert (await client.get("/products/not-a-uuid")).status_code == 422


async def test_update_product(client: AsyncClient, make_token: TokenFactory) -> None:
    _, admin = make_token("admin")
    pid = (await client.post("/products", json=product(), headers=admin)).json()["id"]
    resp = await client.patch(
        f"/products/{pid}", json={"stock": 3, "price": "99.00"}, headers=admin
    )
    assert resp.status_code == 200
    assert resp.json()["stock"] == 3
    assert resp.json()["price"] == "99.00"
    missing = await client.patch(f"/products/{uuid.uuid4()}", json={"stock": 1}, headers=admin)
    assert missing.status_code == 404


async def test_pagination(client: AsyncClient, make_token: TokenFactory) -> None:
    _, admin = make_token("admin")
    for i in range(5):
        await client.post("/products", json=product(name=f"p{i}"), headers=admin)
    first = (await client.get("/products", params={"limit": 2, "offset": 0})).json()
    second = (await client.get("/products", params={"limit": 2, "offset": 2})).json()
    last = (await client.get("/products", params={"limit": 2, "offset": 4})).json()
    assert first["total"] == 5
    assert [len(p["items"]) for p in (first, second, last)] == [2, 2, 1]
    ids = {p["id"] for page in (first, second, last) for p in page["items"]}
    assert len(ids) == 5
    assert (await client.get("/products", params={"limit": 1000})).status_code == 422
