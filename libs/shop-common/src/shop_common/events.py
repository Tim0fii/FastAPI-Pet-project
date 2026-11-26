"""Event contracts exchanged between services over SNS/SQS.

Every message is an :class:`EventEnvelope`. ``event_id`` is the idempotency key that
consumers record in their ``processed_events`` table.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field


class Topic(StrEnum):
    ORDER_EVENTS = "order-events"
    STOCK_EVENTS = "stock-events"


class EventType(StrEnum):
    ORDER_CREATED = "OrderCreated"
    ORDER_STATUS_CHANGED = "OrderStatusChanged"
    STOCK_RESERVED = "StockReserved"
    STOCK_REJECTED = "StockRejected"


class EventEnvelope(BaseModel):
    event_id: uuid.UUID = Field(default_factory=uuid.uuid4)
    event_type: str
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    producer: str
    payload: dict[str, Any]


# --- payloads -------------------------------------------------------------------


class OrderItemPayload(BaseModel):
    product_id: uuid.UUID
    quantity: int = Field(gt=0)


class OrderCreated(BaseModel):
    order_id: uuid.UUID
    user_id: uuid.UUID
    items: list[OrderItemPayload]


class StockReserved(BaseModel):
    order_id: uuid.UUID


class StockRejected(BaseModel):
    order_id: uuid.UUID
    reason: str


OrderStatus = Literal["PENDING", "CONFIRMED", "CANCELLED"]


class OrderStatusChanged(BaseModel):
    order_id: uuid.UUID
    user_id: uuid.UUID
    status: OrderStatus
    total_amount: Decimal
    reason: str | None = None
