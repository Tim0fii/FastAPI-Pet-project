import httpx


async def test_gateway_routes_and_request_id(http: httpx.AsyncClient) -> None:
    resp = await http.get("/products", headers={"X-Request-ID": "e2e-trace-1"})
    assert resp.status_code == 200
    assert resp.headers["x-request-id"] == "e2e-trace-1"
    assert {"items", "total", "limit", "offset"} <= resp.json().keys()


async def test_errors_are_problem_details(http: httpx.AsyncClient) -> None:
    resp = await http.get("/orders")
    assert resp.status_code == 401
    assert resp.headers["content-type"].startswith("application/problem+json")
    assert resp.json()["status"] == 401
