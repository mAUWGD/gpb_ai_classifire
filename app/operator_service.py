"""Операторский контур L2 и клиентские чтения: очередь, карточка, ответ, действия, статусы, обратная связь, трейс."""

import hashlib
import json
from typing import Any

from sqlalchemy import and_, case, func, or_, select, text, tuple_, update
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


def _ticket_or_404(db: Session, ticket_id: str, *, lock: bool = False) -> Ticket:
    ticket = db.get(Ticket, ticket_id, with_for_update=lock)
    if ticket is None:
        raise ApiError(404, "not_found", "Тикет не найден")
    return ticket


def _conv_status_for(ticket_status: str) -> str:
    if ticket_status == "resolved":
        return "resolved"
    if ticket_status == "awaiting_client":
        return "awaiting_client"
    return "awaiting_operator"


def ticket_view(t: Ticket, now=None) -> dict[str, Any]:
    now = now or utcnow()
    overdue = t.sla_breached_at is not None or (
        t.status in {"open", "awaiting_operator"} and t.sla_due_at is not None and t.sla_due_at < now)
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
        "sla_breached": overdue,
        "created_at": _iso(t.created_at),
    }


def list_tickets(db: Session, queue: str, status: str | None, priority: str | None, limit: int,
                 offset: int = 0, *, view: str = "all", sort: str = "priority_desc") -> dict[str, Any]:
    now = utcnow()
    query = select(Ticket).where(Ticket.queue == queue)
    overdue = or_(Ticket.sla_breached_at.is_not(None),
                  and_(Ticket.status.in_(["open", "awaiting_operator"]),
                       Ticket.sla_due_at.is_not(None), Ticket.sla_due_at < now))
    if view == "active":
        query = query.where(Ticket.status != "resolved", ~overdue)
    elif view == "overdue":
        query = query.where(Ticket.status != "resolved", overdue)
    elif view == "resolved":
        query = query.where(Ticket.status == "resolved")
    if status:
        query = query.where(Ticket.status == status)
    if priority:
        query = query.where(Ticket.priority == priority)
    order = {
        "priority_desc": (PRIORITY_RANK.asc(), Ticket.created_at.asc()),
        "priority_asc": (PRIORITY_RANK.desc(), Ticket.created_at.asc()),
        "date_desc": (Ticket.created_at.desc(), PRIORITY_RANK.asc()),
        "date_asc": (Ticket.created_at.asc(), PRIORITY_RANK.asc()),
    }[sort]
    rows = db.scalars(query.order_by(*order, Ticket.id)
                      .offset(offset).limit(limit + 1)).all()
    return {"items": [ticket_view(t, now) for t in rows[:limit]],
            "next_offset": offset + limit if len(rows) > limit else None}


def ticket_detail(db: Session, ticket_id: str, message_limit: int | None = None,
                  before_message: str | None = None) -> dict[str, Any]:
    ticket = _ticket_or_404(db, ticket_id)
    original = db.get(Request, ticket.request_id)
    classification = ((original.result or {}).get("classification") or {}) if original else {}
    query = select(Message).where(Message.conversation_id == ticket.conversation_id)
    if before_message:
        before = db.get(Message, before_message)
        if before is None or before.conversation_id != ticket.conversation_id:
            raise ApiError(404, "not_found", "Сообщение не найдено")
        query = query.where(tuple_(Message.created_at, Message.id) < (before.created_at, before.id))

    previous_page = None
    if message_limit is None:
        messages = db.scalars(query.order_by(Message.created_at, Message.id)).all()
    else:
        rows = db.scalars(query.order_by(Message.created_at.desc(), Message.id.desc())
                          .limit(message_limit + 1)).all()
        messages = list(reversed(rows[:message_limit]))
        if len(rows) > message_limit:
            previous_page = messages[0].id

    events = db.scalars(select(Event).where(Event.ticket_id == ticket.id).order_by(Event.created_at, Event.id)).all()
    agent_query = (
        select(Request.request_id, Request.message_id, Trace.output_masked)
        .join(Trace, Trace.request_id == Request.request_id)
        .where(Request.conversation_id == ticket.conversation_id, Request.result["ticket_id"].astext == ticket.id,
               Trace.step == "agent", Trace.output_masked.is_not(None))
        .order_by(Request.created_at, Request.request_id)
    )
    if message_limit is not None:
        agent_query = agent_query.where(Request.message_id.in_([message.id for message in messages]))
    agent_steps = db.execute(agent_query).all()
    return {
        **ticket_view(ticket),
        "complexity": classification.get("complexity"),
        "previous_message": previous_page,
        "agent_context": [
            {"request_id": request_id, "message_id": message_id, "entities": output.get("entities", {}),
             "operator_draft": output.get("operator_draft"),
             "supervisor": output.get("supervisor")}
            for request_id, message_id, output in agent_steps
        ],
        "messages": [
            {"id": m.id, "author": m.author, "text": m.text if m.author == "client" else mask_pii(m.text),
             "ticket_id": m.ticket_id, "created_at": _iso(m.created_at)}
            for m in messages
        ],
        "events": [
            {"type": e.type,
             "payload": mask_obj({key: value for key, value in e.payload.items() if key != "_reply_idempotency"}),
             "created_at": _iso(e.created_at)}
            for e in events
        ],
    }


def reply(db: Session, op: Operator, ticket_id: str, text: str, close: bool,
          idem_key: str | None = None) -> dict[str, Any]:
    ticket = _ticket_or_404(db, ticket_id, lock=True)
    idempotency = None
    if idem_key:
        key = hashlib.sha256(json.dumps([op.user_id, idem_key]).encode()).hexdigest()
        fingerprint = hashlib.sha256(json.dumps([text, close], ensure_ascii=False).encode()).hexdigest()
        stored = db.scalar(select(Event.payload).where(
            Event.ticket_id == ticket.id,
            Event.type == "operator_reply",
            Event.payload["_reply_idempotency"]["key"].astext == key,
        ))
        if stored:
            record = stored["_reply_idempotency"]
            if record["fingerprint"] != fingerprint:
                raise ApiError(409, "conflict", "Ключ уже использован для другого ответа",
                               {"reason": "idempotency_mismatch"})
            return record["result"]
        idempotency = {"key": key, "fingerprint": fingerprint}

    if ticket.status == "resolved":
        raise ApiError(409, "conflict", "Тикет закрыт. Откройте его перед отправкой ответа",
                       {"reason": "ticket_resolved"})
    conv = db.get(Conversation, ticket.conversation_id)
    now = utcnow()
    new_status = "resolved" if close else "awaiting_client"

    msg = Message(
        id=new_id("msg"), conversation_id=conv.id, author="operator", text=mask_pii(text),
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
    result = {"message_id": msg.id, "ticket_id": ticket.id, "status": new_status}
    payload = {"operator": op.name, "closed": close}
    if idempotency:
        payload["_reply_idempotency"] = {**idempotency, "result": result}
    db.add(Event(conversation_id=conv.id, request_id=ticket.request_id, ticket_id=ticket.id,
                 type="operator_reply", payload=payload, created_at=now))
    emit(db, {
        "type": "message.created", "client_id": conv.client_id, "conversation_id": conv.id,
        "message_id": msg.id, "request_id": ticket.request_id, "author": "operator",
    })
    db.commit()
    return result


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
    ticket = _ticket_or_404(db, ticket_id, lock=True)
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
    req = db.get(Request, request_id, with_for_update=True)
    if req is None or req.client_id != client_id:
        raise ApiError(404, "not_found", "Запрос не найден")
    payload = {"helpful": helpful, "comment": mask_pii(comment) if comment else None}
    existing = db.scalar(select(Event.payload).where(Event.request_id == request_id, Event.type == "feedback")
                         .order_by(Event.id.desc()).limit(1))
    if existing != payload:
        db.add(Event(conversation_id=req.conversation_id, request_id=req.request_id,
                     type="feedback", payload=payload, created_at=utcnow()))
        db.commit()
    return {"status": "recorded", "request_id": req.request_id}


def conversation_view(db: Session, client_id: str, conversation_id: str,
                      if_none_match: str | None = None) -> tuple[dict[str, Any] | None, str]:
    conv = db.get(Conversation, conversation_id)
    if conv is None or conv.client_id != client_id:
        raise ApiError(404, "not_found", "Обращение не найдено")
    tickets = db.scalars(select(Ticket).where(Ticket.conversation_id == conv.id).order_by(Ticket.id)).all()
    message_count = db.scalar(select(func.count()).select_from(Message).where(Message.conversation_id == conv.id))
    feedback_count = db.scalar(select(func.count()).select_from(Event).where(
        Event.conversation_id == conv.id, Event.type == "feedback"
    ))
    revision = [conv.id, conv.status, _iso(conv.last_message_at), message_count, feedback_count,
                [(t.id, t.status) for t in tickets]]
    etag = '"' + hashlib.sha256(json.dumps(revision).encode()).hexdigest() + '"'
    if if_none_match == etag:
        return None, etag

    messages = db.scalars(select(Message).where(Message.conversation_id == conv.id)
                          .order_by(Message.created_at, Message.id)).all()
    auto_replies = {}
    for request_id, result in db.execute(select(Request.request_id, Request.result).where(
        Request.conversation_id == conv.id, Request.decision == "auto"
    )):
        data = result or {}
        if message_id := data.get("reply_message_id"):
            auto_replies[message_id] = {
                "request_id": request_id,
                "feedback_request_id": request_id,
                "sources_count": len(data.get("sources") or []),
            }
    votes = {rid: payload for rid, payload in db.execute(select(Event.request_id, Event.payload).where(
        Event.conversation_id == conv.id, Event.type == "feedback"
    ).order_by(Event.id))}
    for reply_metadata in auto_replies.values():
        reply_metadata["feedback"] = votes.get(reply_metadata["request_id"], {}).get("helpful")

    return {
        "conversation_id": conv.id,
        "status": conv.status,
        "messages": [
            {"id": m.id, "author": m.author, "text": m.text if m.author == "client" else mask_pii(m.text),
             "ticket_id": m.ticket_id, "created_at": _iso(m.created_at), **auto_replies.get(m.id, {})}
            for m in messages
        ],
        "tickets": [{"ticket_id": t.id, "status": t.status} for t in tickets],
    }, etag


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
               percentile_cont(0.5) WITHIN GROUP (
                   ORDER BY greatest(0, extract(epoch FROM (r.updated_at - r.created_at)) * 1000)
               ) AS ready_p50,
               percentile_cont(0.95) WITHIN GROUP (
                   ORDER BY greatest(0, extract(epoch FROM (r.updated_at - r.created_at)) * 1000)
               ) AS ready_p95,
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
        "first_reply_ready_ms_p50": _num(overall["ready_p50"]),
        "first_reply_ready_ms_p95": _num(overall["ready_p95"]),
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
