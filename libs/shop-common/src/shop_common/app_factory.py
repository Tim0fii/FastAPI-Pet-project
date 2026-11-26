"""Builds a FastAPI app with the cross-cutting concerns every service needs."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Protocol

from fastapi import APIRouter, FastAPI

from shop_common.config import BaseServiceSettings
from shop_common.db import Database
from shop_common.errors import PROBLEM_RESPONSES, install_error_handlers
from shop_common.health import router as health_router
from shop_common.logging import configure_logging, get_logger
from shop_common.middleware import BodySizeLimitMiddleware, RequestContextMiddleware
from shop_common.telemetry import instrument_app, instrument_engine, setup_tracing

log = get_logger("shop.app")
MIN_JWT_SECRET_LENGTH = 32


class Worker(Protocol):
    name: str

    async def run(self) -> None: ...


StartupHook = Callable[[FastAPI, AsyncExitStack], Awaitable[Sequence[Worker]]]


def create_service_app(
    settings: BaseServiceSettings,
    *,
    title: str,
    routers: Sequence[APIRouter],
    on_startup: StartupHook | None = None,
    version: str = "0.1.0",
) -> FastAPI:
    if len(settings.jwt_secret.get_secret_value()) < MIN_JWT_SECRET_LENGTH:
        raise RuntimeError(f"JWT_SECRET must be at least {MIN_JWT_SECRET_LENGTH} characters")
    configure_logging(settings.service_name, settings.log_level, settings.log_json)
    tracer_provider = setup_tracing(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        db = Database(settings)
        instrument_engine(db.engine, settings)
        app.state.db = db
        tasks: list[asyncio.Task[None]] = []
        async with AsyncExitStack() as stack:
            stack.push_async_callback(db.dispose)
            if on_startup is not None:
                for worker in await on_startup(app, stack):
                    tasks.append(asyncio.create_task(worker.run(), name=worker.name))
            log.info("service_started", workers=[t.get_name() for t in tasks])
            try:
                yield
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                if tracer_provider is not None:
                    tracer_provider.shutdown()
                log.info("service_stopped")

    app = FastAPI(
        title=title,
        version=version,
        lifespan=lifespan,
        responses=PROBLEM_RESPONSES,
    )
    app.state.settings = settings
    install_error_handlers(app)
    app.include_router(health_router)
    for router in routers:
        app.include_router(router)
    instrument_app(app, settings)
    # Order matters: the outermost middleware is added last.
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.max_body_bytes)
    app.add_middleware(RequestContextMiddleware)
    return app
