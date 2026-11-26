"""Final saga step: tell the customer what happened to their order."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Notification
from shop_common.events import EventEnvelope, OrderStatusChanged
from shop_common.logging import get_logger

log = get_logger(__name__)


def render(event: OrderStatusChanged) -> tuple[str, str]:
    short_id = str(event.order_id)[:8]
    if event.status == "CONFIRMED":
        return (
            f"Order {short_id} confirmed",
            f"Good news! Your order {event.order_id} for {event.total_amount} is confirmed.",
        )
    if event.status == "CANCELLED":
        return (
            f"Order {short_id} cancelled",
            f"Sorry, your order {event.order_id} was cancelled: {event.reason or 'unknown'}.",
        )
    return (f"Order {short_id} updated", f"Your order {event.order_id} is now {event.status}.")


async def handle_order_status_changed(session: AsyncSession, envelope: EventEnvelope) -> None:
    event = OrderStatusChanged.model_validate(envelope.payload)
    subject, body = render(event)
    session.add(
        Notification(
            user_id=event.user_id,
            order_id=event.order_id,
            source_event_id=envelope.event_id,
            channel="email",
            subject=subject,
            body=body,
            status="SENT",
        )
    )
    # Email delivery is simulated: a structured log line stands in for SES.
    log.info(
        "email_sent",
        user_id=str(event.user_id),
        order_id=str(event.order_id),
        subject=subject,
    )
