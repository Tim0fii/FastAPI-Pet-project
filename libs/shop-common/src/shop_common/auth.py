"""JWT issuing (users-service) and verification (every service).

Tokens are signed with a shared HMAC secret that lives in AWS Secrets Manager and is
injected into each ECS task as ``JWT_SECRET``.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from shop_common.config import BaseServiceSettings
from shop_common.errors import ForbiddenError, UnauthorizedError

Role = Literal["user", "admin"]


class TokenClaims(BaseModel):
    sub: uuid.UUID
    email: str
    role: Role
    exp: int
    iat: int
    iss: str
    aud: str


class CurrentUser(BaseModel):
    id: uuid.UUID
    email: str
    role: Role

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


def create_access_token(
    settings: BaseServiceSettings, *, user_id: uuid.UUID, email: str, role: Role
) -> str:
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "email": email,
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=settings.jwt_ttl_seconds)).timestamp()),
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
    }
    return jwt.encode(
        payload, settings.jwt_secret.get_secret_value(), algorithm=settings.jwt_algorithm
    )


def decode_access_token(settings: BaseServiceSettings, token: str) -> CurrentUser:
    try:
        raw = jwt.decode(
            token,
            settings.jwt_secret.get_secret_value(),
            algorithms=[settings.jwt_algorithm],
            audience=settings.jwt_audience,
            issuer=settings.jwt_issuer,
            options={"require": ["exp", "iat", "sub", "iss", "aud"]},
        )
        claims = TokenClaims.model_validate(raw)
    except jwt.ExpiredSignatureError as exc:
        raise UnauthorizedError("Token expired") from exc
    except (jwt.PyJWTError, ValueError) as exc:
        raise UnauthorizedError("Invalid token") from exc
    return CurrentUser(id=claims.sub, email=claims.email, role=claims.role)


_bearer = HTTPBearer(auto_error=False)


async def get_current_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> CurrentUser:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise UnauthorizedError("Missing bearer token")
    settings: BaseServiceSettings = request.app.state.settings
    return decode_access_token(settings, credentials.credentials)


async def require_admin(
    user: Annotated[CurrentUser, Depends(get_current_user)],
) -> CurrentUser:
    if not user.is_admin:
        raise ForbiddenError("Admin role required")
    return user


AuthUser = Annotated[CurrentUser, Depends(get_current_user)]
AdminUser = Annotated[CurrentUser, Depends(require_admin)]
