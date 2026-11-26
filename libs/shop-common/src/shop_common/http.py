"""httpx client for service-to-service calls (propagates X-Request-ID; OTel adds traceparent)."""

from __future__ import annotations

import httpx

from shop_common.logging import request_id_ctx


async def _inject_request_id(request: httpx.Request) -> None:
    request_id = request_id_ctx.get()
    if request_id and "x-request-id" not in request.headers:
        request.headers["x-request-id"] = request_id


def make_http_client(
    base_url: str, *, timeout: float = 5.0, transport: httpx.AsyncBaseTransport | None = None
) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=base_url,
        timeout=httpx.Timeout(timeout, connect=2.0),
        event_hooks={"request": [_inject_request_id]},
        transport=transport or httpx.AsyncHTTPTransport(retries=2),
    )
