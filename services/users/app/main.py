from collections.abc import Sequence
from contextlib import AsyncExitStack

from fastapi import FastAPI

from app.api import auth_router, users_router
from app.config import Settings, get_settings
from shop_common.app_factory import Worker, create_service_app
from shop_common.ratelimit import SlidingWindowRateLimiter


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    async def on_startup(app: FastAPI, _: AsyncExitStack) -> Sequence[Worker]:
        app.state.login_limiter = SlidingWindowRateLimiter(
            settings.login_rate_limit, settings.login_rate_window_seconds
        )
        return []

    return create_service_app(
        settings,
        title="users-service",
        routers=[auth_router, users_router],
        on_startup=on_startup,
    )
