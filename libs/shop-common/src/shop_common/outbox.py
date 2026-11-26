"""Transactional outbox + consumer-side idempotency tables.

Producers never publish to SNS inside a request. They insert an outbox row in the
*same* DB transaction as the business change; :class:`OutboxRelay` publishes pending
rows afterwards. This removes the dual-write problem (DB committed but event lost).
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Any, Protocol

from opentelemetry import propagate
from pydantic import BaseModel
from sqlalchemy import DateTime, Integer, String, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapped, mapped_column

from shop_common.events import EventEnvelope
from shop_common.logging import get_logger, request_id_ctx

log = get_logger("shop.outbox")


class OutboxMixin:
    """Columns for a service's ``outbox`` table (mix into a declarative model)."""

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    topic: Mapped[str] = mapped_column(String(64))
    event_type: Mapped[str] = mapped_column(String(64))
    envelope: Mapped[dict[str, Any]] = mapped_column(JSONB)
    headers: Mapped[dict[str, str]] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(String(1000))


class ProcessedEventMixin:
    """Columns for a consumer's ``processed_events`` (idempotency) table."""

    event_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    event_type: Mapped[str] = mapped_column(String(64))
    processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


def add_outbox_event(
    session: AsyncSession,
    model: type[OutboxMixin],
    *,
    topic: str,
    payload: BaseModel,
    event_type: str,
    producer: str,
) -> EventEnvelope:
    """Stage an event in the outbox; it is published only if the transaction commits."""
    envelope = EventEnvelope(
        event_type=event_type, producer=producer, payload=payload.model_dump(mode="json")
    )
    headers: dict[str, str] = {}
    propagate.inject(headers)  # W3C traceparent/tracestate of the current span
    request_id = request_id_ctx.get()
    if request_id:
        headers["request_id"] = request_id
    row = model()
    row.id = envelope.event_id
    row.topic = topic
    row.event_type = event_type
    row.envelope = envelope.model_dump(mode="json")
    row.headers = headers
    row.attempts = 0
    session.add(row)
    return envelope


class Publisher(Protocol):
    async def publish(self, topic_arn: str, message: str, attributes: dict[str, str]) -> None: ...


class OutboxRelay:
    name = "outbox-relay"

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        model: type[OutboxMixin],
        publisher: Publisher,
        topic_arns: dict[str, str],
        *,
        poll_interval: float = 0.5,
        batch_size: int = 50,
    ) -> None:
        self.session_factory = session_factory
        self.model = model
        self.publisher = publisher
        self.topic_arns = topic_arns
        self.poll_interval = poll_interval
        self.batch_size = batch_size

    async def run(self) -> None:
        log.info("outbox_relay_started", topics=list(self.topic_arns))
        while True:
            try:
                published = await self.publish_pending()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("outbox_relay_iteration_failed")
                published = 0
            if published == 0:
                await asyncio.sleep(self.poll_interval)

    async def publish_pending(self) -> int:
        """Publish one batch. Rows are locked with SKIP LOCKED so N replicas can run."""
        model = self.model
        published = 0
        async with self.session_factory() as session, session.begin():
            stmt = (
                select(model)
                .where(model.published_at.is_(None))
                .order_by(model.created_at)
                .limit(self.batch_size)
                .with_for_update(skip_locked=True)
            )
            rows = (await session.scalars(stmt)).all()
            for row in rows:
                topic_arn = self.topic_arns.get(row.topic)
                if topic_arn is None:
                    row.attempts += 1
                    row.last_error = f"no topic ARN configured for {row.topic!r}"
                    log.error("outbox_unknown_topic", topic=row.topic, event_id=str(row.id))
                    continue
                attributes = {"event_type": row.event_type, **row.headers}
                try:
                    await self.publisher.publish(
                        topic_arn,
                        EventEnvelope.model_validate(row.envelope).model_dump_json(),
                        attributes,
                    )
                except Exception as exc:
                    row.attempts += 1
                    row.last_error = str(exc)[:1000]
                    log.warning(
                        "outbox_publish_failed", event_id=str(row.id), attempts=row.attempts
                    )
                    break  # keep ordering; retry on next poll
                row.published_at = datetime.now(UTC)
                published += 1
                log.info(
                    "event_published",
                    event_id=str(row.id),
                    event_type=row.event_type,
                    topic=row.topic,
                )
        return published
