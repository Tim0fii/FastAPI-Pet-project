"""Fast unit tests for the shared library (no Docker needed)."""

import json
import uuid

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from shop_common.auth import create_access_token, decode_access_token
from shop_common.config import BaseServiceSettings
from shop_common.db_bootstrap import _ident, _literal, plan_from_env
from shop_common.errors import UnauthorizedError
from shop_common.http import make_http_client
from shop_common.logging import request_id_ctx
from shop_common.messaging import SqsConsumer, backoff_seconds
from shop_common.middleware import BodySizeLimitMiddleware
from shop_common.ratelimit import SlidingWindowRateLimiter

SECRET = "unit-test-secret-0123456789abcdefghij"


def settings(**kw: object) -> BaseServiceSettings:
    return BaseServiceSettings(jwt_secret=SECRET, **kw)  # type: ignore[arg-type]


async def test_rate_limiter_window_and_eviction() -> None:
    now = [0.0]
    limiter = SlidingWindowRateLimiter(2, 10, clock=lambda: now[0], max_keys=2)
    assert await limiter.hit("a") is None
    assert await limiter.hit("a") is None
    assert await limiter.hit("a") == 10
    now[0] = 10.5
    assert await limiter.hit("a") is None  # window slid
    await limiter.hit("b")
    await limiter.hit("c")  # forces eviction of stale keys
    assert len(limiter._hits) <= 2


def test_jwt_roundtrip_and_tampering() -> None:
    s = settings()
    uid = uuid.uuid4()
    token = create_access_token(s, user_id=uid, email="a@b.c", role="admin")
    user = decode_access_token(s, token)
    assert user.id == uid
    assert user.is_admin
    with pytest.raises(UnauthorizedError):
        decode_access_token(settings(jwt_audience="other"), token)
    with pytest.raises(UnauthorizedError):
        decode_access_token(s, token[:-2] + "xx")


def test_database_url_escapes_password() -> None:
    s = settings(db_password="p@ss:w/rd", db_host="db", db_name="x")
    assert "p%40ss%3Aw%2Frd@db:5432/x" in s.database_url


def test_backoff_is_exponential_and_capped() -> None:
    assert [backoff_seconds(n) for n in (1, 2, 3)] == [2, 4, 8]
    assert backoff_seconds(50) == 900


def test_parse_supports_raw_and_wrapped_sns() -> None:
    env = {"event_type": "X", "producer": "p", "payload": {}}
    raw = {"Body": json.dumps(env), "MessageAttributes": {"traceparent": {"StringValue": "t"}}}
    parsed, attrs = SqsConsumer._parse(raw)  # type: ignore[arg-type]
    assert parsed.event_type == "X"
    assert attrs == {"traceparent": "t"}
    wrapped = {
        "Body": json.dumps(
            {
                "Type": "Notification",
                "Message": json.dumps(env),
                "MessageAttributes": {"request_id": {"Type": "String", "Value": "r1"}},
            }
        )
    }
    parsed, attrs = SqsConsumer._parse(wrapped)  # type: ignore[arg-type]
    assert parsed.producer == "p"
    assert attrs["request_id"] == "r1"


def test_bootstrap_plan_and_quoting() -> None:
    plan = plan_from_env(
        {"BOOTSTRAP_SERVICES": "users, orders", "USERS_DB_PASSWORD": "a", "ORDERS_DB_PASSWORD": "b"}
    )
    assert [(p.database, p.role) for p in plan] == [
        ("users", "users_svc"),
        ("orders", "orders_svc"),
    ]
    with pytest.raises(ValueError, match="CATALOG_DB_PASSWORD"):
        plan_from_env({"BOOTSTRAP_SERVICES": "catalog"})
    with pytest.raises(ValueError, match="unsafe"):
        _ident('x"; DROP TABLE y; --')
    assert _literal("it's") == "'it''s'"


async def test_http_client_forwards_request_id() -> None:
    seen: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("x-request-id"))
        return httpx.Response(200)

    token = request_id_ctx.set("rid-1")
    try:
        async with make_http_client("http://x", transport=httpx.MockTransport(handler)) as c:
            await c.get("/")
    finally:
        request_id_ctx.reset(token)
    assert seen == ["rid-1"]


async def test_body_limit_counts_streamed_chunks() -> None:
    inner = FastAPI()

    @inner.post("/echo")
    async def echo(payload: dict[str, str]) -> dict[str, str]:
        return payload

    app = BodySizeLimitMiddleware(inner, max_bytes=50)

    async def chunks():  # type: ignore[no-untyped-def]
        yield b'{"a": "'
        yield b"x" * 100
        yield b'"}'

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        ok = await c.post("/echo", json={"a": "b"})
        assert ok.status_code == 200
        too_big = await c.post(
            "/echo", content=chunks(), headers={"content-type": "application/json"}
        )
        assert too_big.status_code == 413
