"""SNS publishing and SQS consuming.

Delivery guarantees:

* SNS -> SQS is at-least-once, so consumers deduplicate by ``event_id`` inside the
  same transaction as their side effects (``processed_events`` table).
* A handler failure leaves the message in the queue; its visibility timeout is set
  with exponential backoff, and after ``maxReceiveCount`` attempts SQS moves it to
  the queue's dead-letter queue (configured by Terraform / the LocalStack init script).
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Awaitable, Callable, Mapping
from contextlib import AsyncExitStack
from typing import TYPE_CHECKING, Any

import aioboto3
from opentelemetry import context as otel_context
from opentelemetry import propagate, trace
from opentelemetry.trace import SpanKind
from pydantic import ValidationError
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from shop_common.config import BaseServiceSettings
from shop_common.events import EventEnvelope
from shop_common.logging import get_logger, request_id_ctx

if TYPE_CHECKING:
    from types_aiobotocore_sns.client import SNSClient
    from types_aiobotocore_sqs.client import SQSClient
    from types_aiobotocore_sqs.type_defs import MessageTypeDef
else:
    SNSClient = SQSClient = MessageTypeDef = Any

log = get_logger("shop.messaging")
tracer = trace.get_tracer("shop.messaging")

Handler = Callable[[AsyncSession, EventEnvelope], Awaitable[None]]

MAX_BACKOFF_SECONDS = 900
_TRACE_KEYS = ("traceparent", "tracestate")


async def open_sns(stack: AsyncExitStack, settings: BaseServiceSettings) -> SNSClient:
    session = aioboto3.Session()
    client: SNSClient = await stack.enter_async_context(
        session.client(
            "sns", region_name=settings.aws_region, endpoint_url=settings.aws_endpoint_url
        )
    )
    return client


async def open_sqs(stack: AsyncExitStack, settings: BaseServiceSettings) -> SQSClient:
    session = aioboto3.Session()
    client: SQSClient = await stack.enter_async_context(
        session.client(
            "sqs", region_name=settings.aws_region, endpoint_url=settings.aws_endpoint_url
        )
    )
    return client


class SnsPublisher:
    def __init__(self, client: SNSClient) -> None:
        self.client = client

    async def publish(self, topic_arn: str, message: str, attributes: dict[str, str]) -> None:
        await self.client.publish(
            TopicArn=topic_arn,
            Message=message,
            MessageAttributes={
                k: {"DataType": "String", "StringValue": v} for k, v in attributes.items() if v
            },
        )


def backoff_seconds(receive_count: int, base: int = 2) -> int:
    """Exponential backoff for redelivery: 2, 4, 8, ... capped at 15 minutes."""
    return int(min(MAX_BACKOFF_SECONDS, base ** max(1, receive_count)))


class SqsConsumer:
    """Long-polls one queue and dispatches envelopes to idempotent handlers."""

    def __init__(
        self,
        *,
        client: SQSClient,
        queue_url: str,
        session_factory: async_sessionmaker[AsyncSession],
        processed_model: type[Any],
        handlers: Mapping[str, Handler],
        wait_time_seconds: int = 10,
        max_messages: int = 10,
    ) -> None:
        self.client = client
        self.queue_url = queue_url
        self.session_factory = session_factory
        self.processed_model = processed_model
        self.handlers = dict(handlers)
        self.wait_time_seconds = wait_time_seconds
        self.max_messages = max_messages
        self.name = f"sqs-consumer:{queue_url.rsplit('/', 1)[-1]}"

    async def run(self) -> None:
        log.info("consumer_started", queue=self.queue_url, events=list(self.handlers))
        while True:
            try:
                await self.poll_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("consumer_poll_failed", queue=self.queue_url)
                await asyncio.sleep(2)

    async def poll_once(self) -> int:
        resp = await self.client.receive_message(
            QueueUrl=self.queue_url,
            MaxNumberOfMessages=self.max_messages,
            WaitTimeSeconds=self.wait_time_seconds,
            MessageAttributeNames=["All"],
            MessageSystemAttributeNames=["ApproximateReceiveCount"],
        )
        messages = resp.get("Messages", [])
        for message in messages:
            await self.process_message(message)
        return len(messages)

    async def process_message(self, message: MessageTypeDef) -> None:
        receipt = message["ReceiptHandle"]
        receive_count = int(message.get("Attributes", {}).get("ApproximateReceiveCount", "1"))
        try:
            envelope, attributes = self._parse(message)
        except (ValueError, ValidationError, KeyError) as exc:
            # Poison message: never succeeds, let redrive move it to the DLQ quickly.
            log.error("message_unparseable", error=str(exc), receive_count=receive_count)
            await self._retry_later(receipt, receive_count)
            return

        carrier = {k: v for k, v in attributes.items() if k in _TRACE_KEYS}
        ctx = propagate.extract(carrier)
        token = otel_context.attach(ctx)
        rid_token = request_id_ctx.set(attributes.get("request_id") or uuid.uuid4().hex)
        try:
            with tracer.start_as_current_span(
                f"consume {envelope.event_type}",
                kind=SpanKind.CONSUMER,
                attributes={
                    "messaging.system": "aws_sqs",
                    "messaging.destination.name": self.queue_url.rsplit("/", 1)[-1],
                    "messaging.message.id": str(envelope.event_id),
                },
            ):
                try:
                    await self.dispatch(envelope)
                except Exception:
                    log.exception(
                        "event_handler_failed",
                        event_id=str(envelope.event_id),
                        event_type=envelope.event_type,
                        receive_count=receive_count,
                    )
                    await self._retry_later(receipt, receive_count)
                    return
            await self.client.delete_message(QueueUrl=self.queue_url, ReceiptHandle=receipt)
        finally:
            request_id_ctx.reset(rid_token)
            otel_context.detach(token)

    async def dispatch(self, envelope: EventEnvelope) -> bool:
        """Run the handler exactly once per ``event_id``. Returns False for duplicates."""
        handler = self.handlers.get(envelope.event_type)
        if handler is None:
            log.info("event_ignored", event_type=envelope.event_type)
            return False
        model = self.processed_model
        async with self.session_factory() as session, session.begin():
            stmt = (
                insert(model)
                .values(event_id=envelope.event_id, event_type=envelope.event_type)
                .on_conflict_do_nothing(index_elements=["event_id"])
                .returning(model.event_id)
            )
            inserted = (await session.execute(stmt)).scalar_one_or_none()
            if inserted is None:
                log.info(
                    "event_duplicate_skipped",
                    event_id=str(envelope.event_id),
                    event_type=envelope.event_type,
                )
                return False
            await handler(session, envelope)
        log.info("event_processed", event_id=str(envelope.event_id), event_type=envelope.event_type)
        return True

    async def _retry_later(self, receipt: str, receive_count: int) -> None:
        try:
            await self.client.change_message_visibility(
                QueueUrl=self.queue_url,
                ReceiptHandle=receipt,
                VisibilityTimeout=backoff_seconds(receive_count),
            )
        except Exception:
            log.exception("change_visibility_failed")

    @staticmethod
    def _parse(message: MessageTypeDef) -> tuple[EventEnvelope, dict[str, str]]:
        body: dict[str, Any] = json.loads(message["Body"])
        attributes = {
            k: v["StringValue"]
            for k, v in message.get("MessageAttributes", {}).items()
            if "StringValue" in v
        }
        # Non-raw SNS delivery wraps the payload; support both modes.
        if body.get("Type") == "Notification" and "Message" in body:
            for k, v in body.get("MessageAttributes", {}).items():
                attributes.setdefault(k, v.get("Value", ""))
            body = json.loads(body["Message"])
        return EventEnvelope.model_validate(body), attributes
