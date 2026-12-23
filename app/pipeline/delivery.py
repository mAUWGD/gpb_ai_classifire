"""Отправка ответов клиенту в канал через шлюз-заглушку.
Повтор по статусу, ключ идемпотентности на сообщение, после MAX_DELIVERY_ATTEMPTS статус failed и событие."""

import logging

from sqlalchemy import select

from ..db import SessionLocal
from ..models import Conversation, Delivery, Event, Message, utcnow

log = logging.getLogger("delivery")
MAX_DELIVERY_ATTEMPTS = 5


class GatewayError(Exception):
    """Шлюз канала не принял сообщение."""


def send_to_channel(channel: str, idempotency_key: str, text: str) -> None:
    """Заглушка шлюза. Реальный шлюз не должен дублировать отправку при повторе с тем же ключом."""
    log.info("sent channel=%s key=%s chars=%d", channel, idempotency_key, len(text))


def deliver_batch(limit: int = 20) -> int:
    sent = 0
    with SessionLocal() as db:
        rows = db.execute(
            select(Delivery, Message, Conversation.client_id)
            .join(Message, Delivery.message_id == Message.id)
            .join(Conversation, Message.conversation_id == Conversation.id)
            .where(Delivery.status == "pending", Delivery.attempts < MAX_DELIVERY_ATTEMPTS)
            .order_by(Delivery.id)
            .limit(limit)
            .with_for_update(of=Delivery, skip_locked=True)
        ).all()

        for delivery, msg, _client_id in rows:
            event_type = None
            try:
                send_to_channel(delivery.channel, delivery.idempotency_key, msg.text)
                delivery.status = "sent"
                event_type = "delivered"
                sent += 1
            except GatewayError as exc:
                delivery.last_error = str(exc)[:500]
            delivery.attempts += 1
            delivery.updated_at = utcnow()
            if event_type is None and delivery.attempts >= MAX_DELIVERY_ATTEMPTS:
                delivery.status = "failed"
                event_type = "delivery_failed"

            if event_type:
                db.add(Event(
                    conversation_id=msg.conversation_id,
                    ticket_id=msg.ticket_id,
                    type=event_type,
                    payload={"delivery_id": delivery.id, "attempts": delivery.attempts},
                    created_at=utcnow(),
                ))
        db.commit()
    return sent
