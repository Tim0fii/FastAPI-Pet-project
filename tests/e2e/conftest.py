"""End-to-end tests: run against the full stack started by `docker compose up`.

Environment:
    E2E_BASE_URL     gateway URL (default http://localhost:8080)
    E2E_AWS_ENDPOINT LocalStack URL used by the idempotency test (default http://localhost:4566)
    E2E_ADMIN_EMAIL  an email listed in ADMIN_EMAILS (default admin@example.com)
    E2E_ADMIN_PASSWORD password for that admin (default admin-password-123)
"""

import asyncio
import os
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import httpx
import pytest

BASE_URL = os.getenv("E2E_BASE_URL", "http://localhost:8080")
AWS_ENDPOINT = os.getenv("E2E_AWS_ENDPOINT", "http://localhost:4566")
ADMIN_EMAIL = os.getenv("E2E_ADMIN_EMAIL", "admin@example.com")
PASSWORD = "e2e-password-123"
ADMIN_PASSWORD = os.getenv("E2E_ADMIN_PASSWORD", "admin-password-123")


@pytest.fixture(scope="session")
async def http() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=10, trust_env=False) as client:
        deadline = time.monotonic() + 60
        while True:  # wait for the gateway (and so every service) to be healthy
            try:
                if (await client.get("/health")).status_code == 200:
                    break
            except httpx.TransportError:
                pass
            if time.monotonic() > deadline:
                pytest.fail(f"gateway at {BASE_URL} is not up")
            await asyncio.sleep(1)
        yield client


async def register_and_login(
    http: httpx.AsyncClient, email: str, password: str = PASSWORD
) -> dict[str, str]:
    resp = await http.post(
        "/auth/register", json={"email": email, "password": password, "full_name": "E2E"}
    )
    assert resp.status_code in (201, 409), resp.text  # admin may already exist
    login = await http.post("/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


@pytest.fixture(scope="session")
async def admin(http: httpx.AsyncClient) -> dict[str, str]:
    return await register_and_login(http, ADMIN_EMAIL, ADMIN_PASSWORD)


@pytest.fixture
async def customer(http: httpx.AsyncClient) -> dict[str, str]:
    return await register_and_login(http, f"customer-{uuid.uuid4().hex[:10]}@example.com")


@pytest.fixture
def create_product(
    http: httpx.AsyncClient, admin: dict[str, str]
) -> Callable[..., Awaitable[dict[str, Any]]]:
    async def _create(stock: int, price: str = "19.99") -> dict[str, Any]:
        resp = await http.post(
            "/products",
            json={
                "sku": f"E2E-{uuid.uuid4().hex[:10]}",
                "name": "E2E product",
                "price": price,
                "stock": stock,
            },
            headers=admin,
        )
        assert resp.status_code == 201, resp.text
        product: dict[str, Any] = resp.json()
        return product

    return _create


async def eventually(
    check: Callable[[], Awaitable[Any]], timeout: float = 30.0, interval: float = 0.5
) -> Any:
    """Poll ``check`` until it returns a truthy value."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = await check()
        if result:
            return result
        await asyncio.sleep(interval)
    raise AssertionError(f"condition not met within {timeout}s")
