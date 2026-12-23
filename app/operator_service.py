"""Операторский контур L2 и клиентские чтения: очередь, карточка, ответ, действия, статусы, обратная связь, трейс."""

from typing import Any

from sqlalchemy import case, select, text, update
from sqlalchemy.orm import Session

from .auth import Operator
from .errors import ApiError
from .models import Conversation, Delivery, Event, Message, Request, Ticket, Trace, new_id, utcnow
from .pipeline.masking import mask_obj, mask_pii
from .realtime import emit

TICKET_STATUSES = {"open", "awaiting_operator", "awaiting_client", "resolved"}
ACTIONS = {"refund", "card_block", "card_unblock", "limit_change", "product_change", "personal_data_change"}
PRIORITY_RANK = case({"critical": 0, "high": 1, "normal": 2, "low": 3}, value=Ticket.priority)


def _iso(dt) -> str | None:
    return dt.isoformat() if dt else None


def _ticket_or_404(db: Session, ticket_id: str) -> Ticket:
    ticket = db.get(Ticket, ticket_id)
    if ticket is None:
        raise ApiError(404, "not_found", "Тикет не найден")
    return ticket


def _conv_status_for(ticket_status: str) -> str:
    if ticket_status == "resolved":
        return "resolved"
    if ticket_status == "awaiting_client":
        return "awaiting_client"
    return "awaiting_operator"


def ticket_view(t: Ticket) -> dict[str, Any]:
    return {
        "ticket_id": t.id,
        "conversation_id": t.conversation_id,
        "request_id": t.request_id,
        "queue": t.queue,
        "priority": t.priority,
        "status": t.status,
        "category": t.category,
        "subcategory": t.subcategory,
        "reason": t.reason,
        "summary": t.summary,
        "assignee": t.assignee,
        "sla_due_at": _iso(t.sla_due_at),
        "sla_breached": t.sla_breached_at is not None,
        "created_at": _iso(t.created_at),
    }


def list_tickets(db: Session, queue: str, status: str | None, priority: str | None, limit: int) -> list[dict]:
    query = select(Ticket).where(Ticket.queue == queue)
    if status:
        query = query.where(Ticket.status == status)
    if priority:
        query = query.where(Ticket.priority == priority)
    rows = db.scalars(query.order_by(PRIORITY_RANK, Ticket.created_at).limit(limit)).all()
    return [ticket_view(t) for t in rows]


def ticket_detail(db: Session, ticket_id: str) -> dict[str, Any]:
    ticket = _ticket_or_404(db, ticket_id)
    messages = db.scalars(
        select(Message).where(Message.conversation_id == ticket.conversation_id).order_by(Message.created_at)
    ).all()
    events = db.scalars(select(Event).where(Event.ticket_id == ticket.id).order_by(Event.created_at)).all()
    agent_steps = db.execute(
        select(Request.request_id, Request.message_id, Trace.output_masked)
        .join(Trace, Trace.request_id == Request.request_id)
        .where(Request.conversation_id == ticket.conversation_id, Request.result["ticket_id"].astext == ticket.id,
               Trace.step == "agent", Trace.output_masked.is_not(None))
        .order_by(Request.created_at, Request.request_id)
    ).all()
    return {
        **ticket_view(ticket),
        "agent_context": [
            {"request_id": request_id, "message_id": message_id, "entities": output.get("entities", {}),
             "operator_draft": output.get("operator_draft")}
            for request_id, message_id, output in agent_steps
        ],
        "messages": [
            {"id": m.id, "author": m.author, "text": m.text, "ticket_id": m.ticket_id, "created_at": _iso(m.created_at)}
            for m in messages
        ],
        "events": [{"type": e.type, "payload": e.payload, "created_at": _iso(e.created_at)} for e in events],
    }


def reply(db: Session, op: Operator, ticket_id: str, text: str, close: bool) -> dict[str, Any]:
    ticket = _ticket_or_404(db, ticket_id)
    conv = db.get(Conversation, ticket.conversation_id)
    now = utcnow()
    new_status = "resolved" if close else "awaiting_client"

    msg = Message(
        id=new_id("msg"), conversation_id=conv.id, author="operator", text=text,
        ticket_id=ticket.id, created_at=now,
    )
    db.add(msg)
    db.flush()
    db.add(Delivery(
        message_id=msg.id, channel=conv.channel, idempotency_key=f"deliver:{msg.id}",
        status="pending", attempts=0, created_at=now, updated_at=now,
    ))
    ticket.status = new_status
    ticket.assignee = op.name
    ticket.updated_at = now
    conv.status = new_status
    conv.last_message_at = now
    db.add(Event(
        conversation_id=conv.id, request_id=ticket.request_id, ticket_id=ticket.id,
        type="operator_reply", payload={"operator": op.name, "closed": close}, created_at=now,
    ))
    emit(db, {
        "type": "message.created", "client_id": conv.client_id, "conversation_id": conv.id,
        "message_id": msg.id, "request_id": ticket.request_id, "author": "operator",
    })
    db.commit()
    return {"message_id": msg.id, "ticket_id": ticket.id, "status": new_status}


def record_action(db: Session, op: Operator, ticket_id: str, action: str, params: dict, confirmed: bool) -> dict:
    if action not in ACTIONS:
        raise ApiError(400, "validation_error", "Неизвестное действие", {"field": "action"})
    if not confirmed:
        raise ApiError(400, "validation_error", "Нужно подтверждение: confirmed должен быть true", {"field": "confirmed"})
    ticket = _ticket_or_404(db, ticket_id)
    # MVP: бэкенд не выполняет финансовые действия, а фиксирует одобрение. Исполнение — защищённый сервис банка.
    db.add(Event(
        conversation_id=ticket.conversation_id, request_id=ticket.request_id, ticket_id=ticket.id,
        type="operator_action",
        payload={"action": action, "params": mask_obj(params), "approved_by": op.name, "role": op.role},
        created_at=utcnow(),
    ))
    db.commit()
    return {"status": "recorded", "ticket_id": ticket.id, "action": action}


def set_status(db: Session, op: Operator, ticket_id: str, status: str) -> dict:
    if status not in TICKET_STATUSES:
        raise ApiError(400, "validation_error", "Недопустимый статус", {"field": "status"})
    ticket = _ticket_or_404(db, ticket_id)
    previous = ticket.status
    now = utcnow()
    ticket.status = status
    ticket.updated_at = now
    db.execute(
        update(Conversation).where(Conversation.id == ticket.conversation_id)
        .values(status=_conv_status_for(status))
    )
    db.add(Event(
        conversation_id=ticket.conversation_id, request_id=ticket.request_id, ticket_id=ticket.id,
        type="status_changed", payload={"from": previous, "to": status, "by": op.name}, created_at=now,
    ))
    db.commit()
    return {"ticket_id": ticket.id, "status": status}


def feedback(db: Session, client_id: str, request_id: str, helpful: bool, comment: str | None) -> dict:
    req = db.get(Request, request_id)
    if req is None or req.client_id != client_id:
        raise ApiError(404, "not_found", "Запрос не найден")
    db.add(Event(
        conversation_id=req.conversation_id, request_id=req.request_id, type="feedback",
        payload={"helpful": helpful, "comment": mask_pii(comment) if comment else None}, created_at=utcnow(),
    ))
    db.commit()
    return {"status": "recorded", "request_id": req.request_id}


def conversation_view(db: Session, client_id: str, conversation_id: str) -> dict[str, Any]:
    conv = db.get(Conversation, conversation_id)
    if conv is None or conv.client_id != client_id:
        raise ApiError(404, "not_found", "Обращение не найдено")
    messages = db.scalars(
        select(Message).where(Message.conversation_id == conv.id).order_by(Message.created_at)
    ).all()
    tickets = db.scalars(select(Ticket).where(Ticket.conversation_id == conv.id)).all()
    return {
        "conversation_id": conv.id,
        "status": conv.status,
        "messages": [
            {"id": m.id, "author": m.author, "text": m.text, "ticket_id": m.ticket_id, "created_at": _iso(m.created_at)}
            for m in messages
        ],
        "tickets": [{"ticket_id": t.id, "status": t.status} for t in tickets],
    }


def trace_view(db: Session, request_id: str) -> dict[str, Any]:
    if db.get(Request, request_id) is None:
        raise ApiError(404, "not_found", "Запрос не найден")
    rows = db.scalars(select(Trace).where(Trace.request_id == request_id).order_by(Trace.id)).all()
    return {
        "request_id": request_id,
        "steps": [
            {
                "step": t.step, "tool": t.tool, "decision": t.decision, "latency_ms": t.latency_ms,
                "tokens_in": t.tokens_in, "tokens_out": t.tokens_out,
                "cost_usd": float(t.cost_usd) if t.cost_usd is not None else None,
                "output_masked": t.output_masked, "versions": t.versions, "error": t.error,
                "created_at": _iso(t.created_at),
            }
            for t in rows
        ],
    }


def _num(value) -> float | None:
    return None if value is None else round(float(value), 6)


def stats(db: Session) -> dict[str, Any]:
    """Сводка для демо и защиты: решения, containment, задержка и стоимость по категориям."""
    totals = db.execute(text("""
        SELECT count(*) AS total,
               count(*) FILTER (WHERE decision = 'auto') AS auto,
               count(*) FILTER (WHERE decision = 'clarify') AS clarify,
               count(*) FILTER (WHERE decision = 'l2') AS l2,
               count(*) FILTER (WHERE decision = 'escalated') AS escalated
        FROM requests WHERE status = 'done'
    """)).mappings().one()
    overall = db.execute(text("""
        WITH t AS (SELECT request_id, sum(latency_ms) AS lat, sum(cost_usd) AS cost FROM traces GROUP BY request_id)
        SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY t.lat) AS p50,
               percentile_cont(0.95) WITHIN GROUP (ORDER BY t.lat) AS p95,
               avg(t.cost) AS cost_avg, sum(t.cost) AS cost_total
        FROM requests r JOIN t ON t.request_id = r.request_id WHERE r.status = 'done'
    """)).mappings().one()
    per_category = db.execute(text("""
        WITH t AS (SELECT request_id, sum(latency_ms) AS lat, sum(cost_usd) AS cost FROM traces GROUP BY request_id)
        SELECT coalesce(r.result->'classification'->>'category', 'unknown') AS category,
               count(*) AS n,
               count(*) FILTER (WHERE r.decision = 'auto') AS auto,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY t.lat) AS latency_p50,
               percentile_cont(0.95) WITHIN GROUP (ORDER BY t.lat) AS latency_p95,
               avg(t.cost) AS cost_avg, sum(t.cost) AS cost_total
        FROM requests r JOIN t ON t.request_id = r.request_id
        WHERE r.status = 'done' GROUP BY 1 ORDER BY n DESC
    """)).mappings().all()
    total = totals["total"]
    return {
        "total": total,
        "decisions": {k: totals[k] for k in ("auto", "clarify", "l2", "escalated")},
        "containment": round(totals["auto"] / total, 4) if total else None,
        "latency_ms_p50": _num(overall["p50"]),
        "latency_ms_p95": _num(overall["p95"]),
        "cost_usd_avg": _num(overall["cost_avg"]),
        "cost_usd_total": _num(overall["cost_total"]),
        "by_category": [
            {
                "category": r["category"], "count": r["n"], "auto": r["auto"],
                "latency_ms_p50": _num(r["latency_p50"]), "latency_ms_p95": _num(r["latency_p95"]),
                "cost_usd_avg": _num(r["cost_avg"]), "cost_usd_total": _num(r["cost_total"]),
            }
            for r in per_category
        ],
    }
