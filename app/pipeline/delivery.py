"""Deliver channel messages with stable keys and bounded retries."""

import logging
from datetime import timedelta

import httpx
from sqlalchemy import or_, select

from ..config import DELIVERY_WEBHOOK_CHANNELS, DELIVERY_WEBHOOK_TOKEN, DELIVERY_WEBHOOK_URL
from ..db import SessionLocal
from ..models import Conversation, Delivery, Event, Message, utcnow
from .masking import mask_pii

log = logging.getLogger("delivery")
MAX_DELIVERY_ATTEMPTS = 5


class GatewayError(Exception):
    """The configured channel adapter did not accept the message."""


def send_to_channel(http: httpx.Client, delivery: Delivery, message: Message, conversation: Conversation) -> None:
    if not DELIVERY_WEBHOOK_URL or delivery.channel not in DELIVERY_WEBHOOK_CHANNELS:
        log.info("simulated delivery channel=%s message_id=%s", delivery.channel, message.id)
        return
    headers = {"Idempotency-Key": delivery.idempotency_key}
    if DELIVERY_WEBHOOK_TOKEN:
        headers["Authorization"] = f"Bearer {DELIVERY_WEBHOOK_TOKEN}"
    try:
        response = http.post(DELIVERY_WEBHOOK_URL, headers=headers, json={
            "channel": delivery.channel,
            "client_id": conversation.client_id,
            "conversation_id": conversation.id,
            "external_thread_id": conversation.external_thread_id,
            "message_id": message.id,
            "author": message.author,
            "text": mask_pii(message.text),
        })
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        raise GatewayError(f"HTTP {exc.response.status_code}") from None
    except httpx.HTTPError as exc:
        raise GatewayError(type(exc).__name__) from None


def deliver_batch(limit: int = 20) -> int:
    sent = 0
    with httpx.Client(timeout=3, follow_redirects=False) as http:
        for _ in range(limit):
            with SessionLocal() as db:
                row = db.execute(
                    select(Delivery, Message, Conversation)
                    .join(Message, Delivery.message_id == Message.id)
                    .join(Conversation, Message.conversation_id == Conversation.id)
                    .where(Delivery.status == "pending", Delivery.attempts < MAX_DELIVERY_ATTEMPTS,
                           or_(Delivery.attempts == 0, Delivery.updated_at <= utcnow() - timedelta(seconds=5)))
                    .order_by(Delivery.id)
                    .limit(1)
                    .with_for_update(of=Delivery, skip_locked=True)
                ).first()
                if row is None:
                    break
                delivery, msg, conversation = row
                event_type = None
                try:
                    send_to_channel(http, delivery, msg, conversation)
                    delivery.status = "sent"
                    delivery.last_error = None
                    event_type = "delivered"
                    sent += 1
                except GatewayError as exc:
                    delivery.last_error = str(exc)
                delivery.attempts += 1
                delivery.updated_at = utcnow()
                if event_type is None and delivery.attempts >= MAX_DELIVERY_ATTEMPTS:
                    delivery.status = "failed"
                    event_type = "delivery_failed"
                if event_type:
                    db.add(Event(
                        conversation_id=msg.conversation_id, ticket_id=msg.ticket_id,
                        type=event_type, payload={
                            "delivery_id": delivery.id,
                            "attempts": delivery.attempts,
                            "simulated": not DELIVERY_WEBHOOK_URL or delivery.channel not in DELIVERY_WEBHOOK_CHANNELS,
                        },
                        created_at=utcnow(),
                    ))
                db.commit()
    return sent
