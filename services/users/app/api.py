from typing import Annotated, Literal, cast

from fastapi import APIRouter, Depends, Request, status
from pwdlib import PasswordHash
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.config import Settings
from app.models import User
from app.schemas import LoginRequest, RegisterRequest, TokenResponse, UserOut
from shop_common.auth import AuthUser, create_access_token
from shop_common.db import SessionDep
from shop_common.errors import ConflictError, NotFoundError, TooManyRequestsError, UnauthorizedError
from shop_common.logging import get_logger
from shop_common.ratelimit import SlidingWindowRateLimiter

log = get_logger(__name__)
password_hash = PasswordHash.recommended()  # Argon2id
# Verified when the email is unknown, so response timing does not reveal accounts.
_DUMMY_HASH = password_hash.hash("timing-equalizer-password")

auth_router = APIRouter(prefix="/auth", tags=["auth"])
users_router = APIRouter(prefix="/users", tags=["users"])


def get_settings_dep(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


SettingsDep = Annotated[Settings, Depends(get_settings_dep)]


async def login_rate_limit(request: Request, body: LoginRequest) -> None:
    limiter: SlidingWindowRateLimiter = request.app.state.login_limiter
    client_ip = request.client.host if request.client else "unknown"
    # Limit per IP and per account, so neither credential stuffing from one IP nor a
    # distributed attack on one account can brute-force passwords.
    for key in (f"ip:{client_ip}", f"email:{body.email}"):
        retry_after = await limiter.hit(key)
        if retry_after is not None:
            log.warning("login_rate_limited", key_type=key.split(":", 1)[0])
            raise TooManyRequestsError(retry_after)


@auth_router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def register(body: RegisterRequest, session: SessionDep, settings: SettingsDep) -> User:
    role = "admin" if body.email in {e.lower() for e in settings.admin_emails} else "user"
    user = User(
        email=body.email,
        password_hash=password_hash.hash(body.password),
        full_name=body.full_name,
        role=role,
    )
    session.add(user)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise ConflictError("Email is already registered") from exc
    await session.refresh(user)
    log.info("user_registered", user_id=str(user.id), role=role)
    return user


@auth_router.post("/login", response_model=TokenResponse, dependencies=[Depends(login_rate_limit)])
async def login(body: LoginRequest, session: SessionDep, settings: SettingsDep) -> TokenResponse:
    user = await session.scalar(select(User).where(User.email == body.email))
    if user is None:
        password_hash.verify(body.password, _DUMMY_HASH)
        raise UnauthorizedError("Invalid email or password")
    valid, new_hash = password_hash.verify_and_update(body.password, user.password_hash)
    if not valid:
        raise UnauthorizedError("Invalid email or password")
    if new_hash is not None:  # parameters upgraded: transparently rehash
        user.password_hash = new_hash
        await session.commit()
    token = create_access_token(
        settings,
        user_id=user.id,
        email=user.email,
        role=cast(Literal["user", "admin"], user.role),
    )
    return TokenResponse(access_token=token, expires_in=settings.jwt_ttl_seconds)


@users_router.get("/me", response_model=UserOut)
async def me(current: AuthUser, session: SessionDep) -> User:
    user = await session.get(User, current.id)
    if user is None:
        raise NotFoundError("User not found")
    return user
