"""Cross-cutting behaviour: health, readiness, request id, body limits, metrics."""

from httpx import AsyncClient


async def test_health_and_ready(client: AsyncClient) -> None:
    health = await client.get("/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok", "service": "users"}
    ready = await client.get("/ready")
    assert ready.status_code == 200
    assert ready.json()["status"] == "ready"


async def test_request_id_is_propagated(client: AsyncClient) -> None:
    resp = await client.get("/health", headers={"X-Request-ID": "abc-123"})
    assert resp.headers["x-request-id"] == "abc-123"
    generated = await client.get("/health", headers={"X-Request-ID": "bad id with spaces!"})
    assert generated.headers["x-request-id"] != "bad id with spaces!"
    assert len(generated.headers["x-request-id"]) == 32


async def test_body_size_limit(client: AsyncClient) -> None:
    huge = "x" * (1_048_576 + 1)
    resp = await client.post(
        "/auth/register",
        content=huge,
        headers={"content-type": "application/json"},
    )
    assert resp.status_code == 413
    assert resp.headers["content-type"] == "application/problem+json"


async def test_unknown_route_is_problem_json(client: AsyncClient) -> None:
    resp = await client.get("/nope")
    assert resp.status_code == 404
    assert resp.json()["status"] == 404


async def test_metrics_endpoint(client: AsyncClient) -> None:
    await client.get("/health")
    resp = await client.get("/metrics")
    assert resp.status_code == 200
    assert "http_requests_total" in resp.text or "http_request_duration" in resp.text
