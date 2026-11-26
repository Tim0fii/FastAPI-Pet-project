import uuid

import jwt
from httpx import AsyncClient

from app.config import Settings
from shop_common.auth import create_access_token

ADMIN_EMAIL = "admin@example.com"

PASSWORD = "correct-horse-battery"


async def register(client: AsyncClient, email: str = "alice@example.com") -> dict[str, object]:
    resp = await client.post(
        "/auth/register",
        json={"email": email, "password": PASSWORD, "full_name": "Alice"},
    )
    assert resp.status_code == 201, resp.text
    body: dict[str, object] = resp.json()
    return body


async def login(client: AsyncClient, email: str = "alice@example.com") -> str:
    resp = await client.post("/auth/login", json={"email": email, "password": PASSWORD})
    assert resp.status_code == 200, resp.text
    token: str = resp.json()["access_token"]
    return token


async def test_register_login_me_flow(client: AsyncClient, settings: Settings) -> None:
    user = await register(client, "Alice@Example.com")
    assert user["email"] == "alice@example.com"  # normalised
    assert user["role"] == "user"
    assert "password" not in user
    assert "password_hash" not in user

    token = await login(client)
    claims = jwt.decode(
        token,
        settings.jwt_secret.get_secret_value(),
        algorithms=["HS256"],
        audience=settings.jwt_audience,
    )
    assert claims["sub"] == user["id"]
    assert claims["role"] == "user"

    me = await client.get("/users/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["id"] == user["id"]


async def test_admin_email_gets_admin_role(client: AsyncClient) -> None:
    user = await register(client, ADMIN_EMAIL)
    assert user["role"] == "admin"


async def test_duplicate_registration_conflicts(client: AsyncClient) -> None:
    await register(client)
    resp = await client.post(
        "/auth/register",
        json={"email": "alice@example.com", "password": PASSWORD, "full_name": "Again"},
    )
    assert resp.status_code == 409
    assert resp.headers["content-type"] == "application/problem+json"
    body = resp.json()
    assert body["title"] == "Conflict"
    assert body["status"] == 409
    assert body["request_id"] == resp.headers["x-request-id"]


async def test_register_validation_problem_details(client: AsyncClient) -> None:
    resp = await client.post(
        "/auth/register", json={"email": "not-an-email", "password": "short", "full_name": ""}
    )
    assert resp.status_code == 422
    body = resp.json()
    assert body["title"] == "Validation Error"
    fields = {tuple(e["loc"])[-1] for e in body["errors"]}
    assert {"email", "password", "full_name"} <= fields


async def test_register_rejects_unknown_fields(client: AsyncClient) -> None:
    resp = await client.post(
        "/auth/register",
        json={"email": "a@example.com", "password": PASSWORD, "full_name": "A", "role": "admin"},
    )
    assert resp.status_code == 422


async def test_login_wrong_password_and_unknown_user(client: AsyncClient) -> None:
    await register(client)
    wrong = await client.post(
        "/auth/login", json={"email": "alice@example.com", "password": "wrong-password"}
    )
    assert wrong.status_code == 401
    assert wrong.headers["www-authenticate"] == "Bearer"
    unknown = await client.post(
        "/auth/login", json={"email": "nobody@example.com", "password": PASSWORD}
    )
    assert unknown.status_code == 401
    assert wrong.json()["detail"] == unknown.json()["detail"]  # no account enumeration


async def test_login_is_rate_limited(client: AsyncClient) -> None:
    await register(client)
    statuses = []
    for _ in range(6):
        resp = await client.post(
            "/auth/login", json={"email": "alice@example.com", "password": "wrong-password"}
        )
        statuses.append(resp.status_code)
    assert statuses[:5] == [401] * 5
    assert statuses[5] == 429
    assert int(resp.headers["retry-after"]) >= 1


async def test_me_requires_valid_token(client: AsyncClient, settings: Settings) -> None:
    assert (await client.get("/users/me")).status_code == 401
    bad = await client.get("/users/me", headers={"Authorization": "Bearer garbage"})
    assert bad.status_code == 401
    assert bad.json()["detail"] == "Invalid token"

    forged = jwt.encode(
        {"sub": str(uuid.uuid4()), "role": "admin"}, "another-secret-" + "y" * 32, "HS256"
    )
    resp = await client.get("/users/me", headers={"Authorization": f"Bearer {forged}"})
    assert resp.status_code == 401


async def test_me_for_deleted_user_is_404(client: AsyncClient, settings: Settings) -> None:
    token = create_access_token(settings, user_id=uuid.uuid4(), email="ghost@x.io", role="user")
    resp = await client.get("/users/me", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 404


async def test_expired_token(client: AsyncClient, settings: Settings) -> None:
    expired = settings.model_copy(update={"jwt_ttl_seconds": -10})
    token = create_access_token(expired, user_id=uuid.uuid4(), email="a@b.io", role="user")
    resp = await client.get("/users/me", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 401
    assert resp.json()["detail"] == "Token expired"
