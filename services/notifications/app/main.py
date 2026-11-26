from collections.abc import Sequence
from contextlib import AsyncExitStack

from fastapi import FastAPI

from app.api import router
from app.config import Settings, get_settings
from app.handlers import handle_order_status_changed
from app.models import ProcessedEvent
from shop_common.app_factory import Worker, create_service_app
from shop_common.db import Database
from shop_common.events import EventType
from shop_common.messaging import SqsConsumer, open_sqs


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    async def on_startup(app: FastAPI, stack: AsyncExitStack) -> Sequence[Worker]:
        if not settings.consumer_enabled:
            return []
        db: Database = app.state.db
        sqs = await open_sqs(stack, settings)
        return [
            SqsConsumer(
                client=sqs,
                queue_url=settings.order_events_queue_url,
                session_factory=db.session_factory,
                processed_model=ProcessedEvent,
                handlers={EventType.ORDER_STATUS_CHANGED: handle_order_status_changed},
                wait_time_seconds=settings.sqs_wait_time_seconds,
            )
        ]

    return create_service_app(
        settings, title="notifications-service", routers=[router], on_startup=on_startup
    )
