from collections.abc import Sequence
from contextlib import AsyncExitStack

from fastapi import FastAPI

from app.api import router
from app.catalog_client import CatalogClient
from app.config import Settings, get_settings
from app.handlers import handle_stock_rejected, handle_stock_reserved
from app.models import OutboxMessage, ProcessedEvent
from shop_common.app_factory import Worker, create_service_app
from shop_common.db import Database
from shop_common.events import EventType, Topic
from shop_common.http import make_http_client
from shop_common.messaging import SnsPublisher, SqsConsumer, open_sns, open_sqs
from shop_common.outbox import OutboxRelay


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    async def on_startup(app: FastAPI, stack: AsyncExitStack) -> Sequence[Worker]:
        db: Database = app.state.db
        if not hasattr(app.state, "catalog"):  # tests may inject a fake transport
            http = await stack.enter_async_context(
                make_http_client(settings.catalog_url, timeout=settings.catalog_timeout_seconds)
            )
            app.state.catalog = CatalogClient(http)
        workers: list[Worker] = []
        if settings.outbox_relay_enabled:
            sns = await open_sns(stack, settings)
            workers.append(
                OutboxRelay(
                    db.session_factory,
                    OutboxMessage,
                    SnsPublisher(sns),
                    {Topic.ORDER_EVENTS: settings.order_events_topic_arn},
                    poll_interval=settings.outbox_poll_interval,
                )
            )
        if settings.consumer_enabled:
            sqs = await open_sqs(stack, settings)
            workers.append(
                SqsConsumer(
                    client=sqs,
                    queue_url=settings.stock_events_queue_url,
                    session_factory=db.session_factory,
                    processed_model=ProcessedEvent,
                    handlers={
                        EventType.STOCK_RESERVED: handle_stock_reserved,
                        EventType.STOCK_REJECTED: handle_stock_rejected,
                    },
                    wait_time_seconds=settings.sqs_wait_time_seconds,
                )
            )
        return workers

    return create_service_app(
        settings, title="orders-service", routers=[router], on_startup=on_startup
    )
