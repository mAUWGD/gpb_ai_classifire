"""SLA-наблюдатель: тикеты, просроченные по sla_due_at, получают отметку и приоритет выше на уровень.
Тикеты в ожидании клиента не просрачиваются. Повторный запуск не трогает уже отмеченные тикеты."""

import logging

from sqlalchemy import select

from .db import SessionLocal
from .models import Event, Ticket, utcnow

log = logging.getLogger("sla")
NEXT_PRIORITY = {"low": "normal", "normal": "high", "high": "critical", "critical": "critical"}


def sweep(limit: int = 50) -> int:
    now = utcnow()
    breached = 0
    with SessionLocal() as db:
        rows = db.scalars(
            select(Ticket)
            .where(
                Ticket.status.in_(["open", "awaiting_operator"]),
                Ticket.sla_due_at < now,
                Ticket.sla_breached_at.is_(None),
            )
            .limit(limit)
            .with_for_update(skip_locked=True)
        ).all()
        for ticket in rows:
            previous = ticket.priority
            ticket.priority = NEXT_PRIORITY[previous]
            ticket.sla_breached_at = now
            ticket.updated_at = now
            db.add(Event(
                conversation_id=ticket.conversation_id, request_id=ticket.request_id, ticket_id=ticket.id,
                type="sla_breach", payload={"from": previous, "to": ticket.priority}, created_at=now,
            ))
            breached += 1
        db.commit()
    if breached:
        log.info("SLA breached: %d tickets", breached)
    return breached
