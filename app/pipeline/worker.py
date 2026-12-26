"""Воркер: забирает pending-запросы и выполняет три части бэкенда.
1. Приём и контекст: тред, история, профиль из CRM (с деградацией).
2. Маршрутизация: вызов агента по контракту, затем политика HITL.
3. Исполнение: сообщение клиенту, тикет L2, события, трейсы, статус запроса, уведомление по WebSocket.
"""

import logging
import time
from collections.abc import Callable
from decimal import Decimal
from threading import Event as StopSignal, Thread
from typing import Any

from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from ..config import DELIVERY_POLL_S, MAX_ATTEMPTS, SLA_SWEEP_S, WORKER_LEASE_S, WORKER_POLL_S
from ..client_auth import REGISTERED_PREFIX
from ..crm_client import CrmClient, CrmContext, CrmUnavailable
from ..db import SessionLocal, engine
from ..knowledge_sources import citeable_sources, knowledge_version
from ..models import ClientAccount, Conversation, Delivery, Event, Message, Request, Ticket, Trace, new_id, utcnow
from ..realtime import emit
from .agent_client import AgentClient, AgentInvalid, AgentUnavailable
from ..sla import sweep
from .delivery import deliver_batch
from .contract import AgentResponse
from .masking import mask_obj, mask_pii
from .policy import POLICY_VERSION, Decision, decide

log = logging.getLogger("worker")

DEFAULT_CLARIFY = "Уточните, пожалуйста, что именно вас интересует?"
HANDOVER_TEXT = "Передали специалисту. Ответим в этом обращении."
SLA_MINUTES = {"critical": 15, "high": 60, "normal": 240, "low": 1440}

# Один запрос на обращение в работе. Аренда (lease) возвращает зависший запрос в очередь.
# Advisory-lock по обращению сериализует захват, иначе два воркера могут взять два сообщения одного треда.
CLAIM_SQL = text("""
WITH candidate AS (
    SELECT r.request_id
    FROM requests r
    WHERE (r.status = 'pending' OR (r.status = 'processing' AND r.lease_until < now()))
      AND NOT EXISTS (
          SELECT 1 FROM requests o
          WHERE o.conversation_id = r.conversation_id
            AND o.status = 'processing'
            AND o.lease_until >= now()
            AND o.request_id <> r.request_id
      )
      AND pg_try_advisory_xact_lock(hashtext(r.conversation_id))
    ORDER BY r.created_at
    LIMIT 1
    FOR UPDATE SKIP LOCKED
)
UPDATE requests
SET status = 'processing',
    attempts = requests.attempts + 1,
    lease_until = now() + make_interval(secs => :lease),
    updated_at = now()
FROM candidate
WHERE requests.request_id = candidate.request_id
RETURNING requests.request_id, requests.attempts
""")


def claim_one():
    with engine.begin() as conn:
        return conn.execute(CLAIM_SQL, {"lease": WORKER_LEASE_S}).first()


def _ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


# ---------- 1. Приём и контекст ----------

def _load(db: Session, request_id: str) -> dict[str, Any]:
    req = db.get(Request, request_id)
    msg = db.get(Message, req.message_id)
    rows = db.scalars(
        select(Message)
        .where(Message.conversation_id == req.conversation_id, Message.created_at <= msg.created_at)
        .order_by(Message.created_at, Message.id)
    ).all()
    history = [{"author": m.author, "text": m.text} for m in rows if m.id != msg.id]
    prev_decision = db.scalar(
        select(Request.decision)
        .where(
            Request.conversation_id == req.conversation_id,
            Request.request_id != req.request_id,
            Request.created_at < req.created_at,
        )
        .order_by(Request.created_at.desc())
        .limit(1)
    )
    return {
        "request_id": req.request_id,
        "client_id": req.client_id,
        "conversation_id": req.conversation_id,
        "channel": req.channel,
        "message_id": msg.id,
        "text": msg.text,
        "attachments_meta": msg.attachments_meta or [],
        "history": history,
        "repeat_clarify": prev_decision == "clarify" and bool(history) and history[-1]["author"] == "agent",
    }


def _agent_payload(data: dict[str, Any], crm_ctx) -> dict[str, Any]:
    # Имя клиента агенту не передаём: нужны только сегмент, срок и продукты
    client = None
    if crm_ctx is not None:
        client = {
            "segment": crm_ctx.client_segment,
            "tenure_months": crm_ctx.tenure_months,
            "active_products": list(crm_ctx.active_products),
        }
    return {
        "request_id": data["request_id"],
        "conversation_id": data["conversation_id"],
        "trace_id": data["request_id"],
        "idempotency_key": data["request_id"],
        "text": data["text"],
        "channel": data["channel"],
        "attachments_meta": data.get("attachments_meta", []),
        "client": client,
        "history": data["history"],
        "is_clarification_reply": data.get("repeat_clarify", False),
    }


# ---------- оркестрация ----------

def process(claim, agent: AgentClient, crm: CrmClient) -> None:
    exhausted = claim.attempts > MAX_ATTEMPTS
    with SessionLocal() as db:
        data = _load(db, claim.request_id)
        request = db.get(Request, claim.request_id, with_for_update=True, populate_existing=True)
        if request.status != "processing" or request.attempts != claim.attempts:
            return
        active = db.scalar(
            select(Ticket)
            .where(Ticket.conversation_id == data["conversation_id"], Ticket.status.in_(ACTIVE_TICKET_STATUSES))
            .order_by(Ticket.created_at.desc(), Ticket.id)
            .limit(1)
            .with_for_update()
        )
        if active is not None:
            decision = Decision("l2", "active_operator_ticket", active.priority, reason="active_operator_ticket")
            _execute(db, data, decision, None, None, False, 0, 0, attempt=claim.attempts, active_ticket=active)
            db.commit()
            return
        account = db.get(ClientAccount, data["client_id"]) if data["client_id"].startswith(REGISTERED_PREFIX) else None

    crm_ctx, crm_degraded, crm_ms = None, False, 0
    agent_resp: AgentResponse | None = None
    agent_err: str | None = None
    agent_ms = 0

    if exhausted:
        # Попытки исчерпаны: агента не вызываем, передаём человеку
        agent_err = "exhausted"
    else:
        started = time.monotonic()
        try:
            if account is not None:
                now = utcnow()
                months = (now.year - account.created_at.year) * 12 + now.month - account.created_at.month
                if now.day < account.created_at.day:
                    months -= 1
                crm_ctx = CrmContext(account.client_id, account.name, "mass", max(0, months), ())
            else:
                crm_ctx = crm.get_context(data["client_id"])
        except CrmUnavailable:
            crm_degraded = True
        crm_ms = _ms(started)

        started = time.monotonic()
        try:
            agent_resp = agent.process(_agent_payload(data, crm_ctx))
        except AgentUnavailable:
            agent_err = "unavailable"
        except AgentInvalid:
            agent_err = "invalid"
        agent_ms = _ms(started)

    segment = crm_ctx.client_segment if crm_ctx else None
    decision = decide(agent_resp, agent_err, segment, data["repeat_clarify"])

    with SessionLocal() as db:
        _execute(db, data, decision, agent_resp, agent_err, crm_degraded, crm_ms, agent_ms, attempt=claim.attempts)
        db.commit()


# ---------- 3. Исполнение ----------

PRIORITY_RANK = {"low": 0, "normal": 1, "high": 2, "critical": 3}
ACTIVE_TICKET_STATUSES = ("open", "awaiting_operator", "awaiting_client")


def _create_ticket(db: Session, data: dict, resp: AgentResponse | None, decision: Decision, now) -> tuple[str, bool]:
    """Возвращает (id тикета, переиспользован ли). В одном обращении не больше одного активного тикета:
    повторное сообщение клиента дополняет существующий, а не создаёт второй."""
    active = db.scalar(
        select(Ticket)
        .where(Ticket.conversation_id == data["conversation_id"], Ticket.status.in_(ACTIVE_TICKET_STATUSES))
        .order_by(Ticket.created_at.desc())
        .limit(1)
        .with_for_update()
    )
    if active is not None:
        if PRIORITY_RANK[decision.priority] > PRIORITY_RANK[active.priority]:
            active.priority = decision.priority
        if decision.branch == "escalated" or (resp and resp.routing and resp.routing.requires_hitl_review):
            active.reason = decision.reason or decision.rule
        active.status = "awaiting_operator"
        active.updated_at = now
        return active.id, True

    key = f"ticket:{data['request_id']}"
    summary_source = resp.summary if resp and resp.summary else data["text"]
    stmt = (
        pg_insert(Ticket)
        .values(
            id=new_id("TKT"),
            conversation_id=data["conversation_id"],
            request_id=data["request_id"],
            idempotency_key=key,
            queue="l2",
            priority=decision.priority,
            status="open",
            category=resp.category if resp else None,
            subcategory=resp.subcategory if resp else None,
            reason=decision.reason or decision.rule,
            summary=mask_pii(summary_source)[:1000],
            sla_due_at=now + _sla(decision.priority),
            created_at=now,
            updated_at=now,
        )
        .on_conflict_do_nothing(index_elements=["idempotency_key"])
    )
    db.execute(stmt)
    return db.scalar(select(Ticket.id).where(Ticket.idempotency_key == key)), False


def _sla(priority: str):
    from datetime import timedelta

    return timedelta(minutes=SLA_MINUTES.get(priority, SLA_MINUTES["normal"]))


def _execute(
    db: Session,
    data: dict,
    decision: Decision,
    resp: AgentResponse | None,
    agent_err: str | None,
    crm_degraded: bool,
    crm_ms: int,
    agent_ms: int,
    *,
    attempt: int | None = None,
    active_ticket: Ticket | None = None,
) -> None:
    now = utcnow()
    rid = data["request_id"]

    # Защита от повторного исполнения: если аренда истекла и запрос уже обработан другим воркером,
    # второй раз сообщение клиенту не пишем
    locked = db.get(Request, rid, with_for_update=True, populate_existing=True)
    if locked is None or locked.status == "done" or (
        attempt is not None and (locked.status != "processing" or locked.attempts != attempt)
    ):
        db.rollback()
        return

    # Трейсы: по одной строке на шаг, только маскированные данные
    agent_output = {}
    if active_ticket is not None:
        agent_output["skipped"] = "active_operator_ticket"
    if resp and resp.supervisor:
        agent_output["supervisor"] = resp.supervisor.model_dump()
    if resp and resp.entities:
        agent_output["entities"] = resp.entities
    if resp and resp.operator_draft and decision.branch in ("l2", "escalated"):
        agent_output["operator_draft"] = resp.operator_draft.model_dump()
    sources = resp.reply.sources if decision.branch == "auto" and resp and resp.reply else []
    source_version = knowledge_version() if sources else None
    if sources:
        agent_output["sources"] = sources
        agent_output["knowledge_version"] = source_version
    db.add(Trace(
        request_id=rid, step="context", latency_ms=crm_ms,
        error="crm_degraded" if crm_degraded else None, versions={}, created_at=now,
    ))
    db.add(Trace(
        request_id=rid, step="agent", latency_ms=agent_ms,
        tokens_in=resp.usage.tokens_in if resp else None,
        tokens_out=resp.usage.tokens_out if resp else None,
        cost_usd=Decimal(str(resp.usage.cost_usd)) if resp else None,
        versions=resp.versions.model_dump() if resp else {},
        output_masked=mask_obj(agent_output) if agent_output else None,
        error=agent_err, created_at=now,
    ))
    db.add(Trace(
        request_id=rid, step="policy", tool="decide", decision=decision.branch,
        output_masked={
            "rule": decision.rule,
            "priority": decision.priority,
            **({"routing": resp.routing.model_dump()} if resp and resp.routing else {}),
        },
        versions={"policy": POLICY_VERSION}, created_at=now,
    ))

    ticket_id = None
    ticket_reused = False
    escalation_reason = None
    handoff_reason = None

    if active_ticket is not None:
        ticket_id, ticket_reused = active_ticket.id, True
        active_ticket.status = "awaiting_operator"
        active_ticket.updated_at = now
        incoming = db.get(Message, data["message_id"])
        incoming.ticket_id = ticket_id
        text_out = None
        conv_status = "awaiting_operator"
        event_type = "routed_l2"
        handoff_reason = decision.reason or decision.rule
    elif decision.branch in ("l2", "escalated"):
        ticket_id, ticket_reused = _create_ticket(db, data, resp, decision, now)
        text_out = HANDOVER_TEXT
        conv_status = "awaiting_operator"
        event_type = "routed_l2" if decision.branch == "l2" else "escalated"
        handoff_reason = decision.reason or decision.rule
        escalation_reason = handoff_reason
    else:  # L1: ответ, в том числе с вопросом клиенту
        asking = decision.branch == "clarify"
        if asking:
            text_out = resp.clarify_question if resp and resp.clarify_question else DEFAULT_CLARIFY
        else:
            text_out = resp.reply.text
        conv_status = "awaiting_client" if asking else "open"
        event_type = "clarify_sent" if asking else "auto_resolved"

    msg = None
    if text_out is not None:
        text_out = mask_pii(text_out)
        msg = Message(
            id=new_id("msg"), conversation_id=data["conversation_id"], author="agent",
            text=text_out, ticket_id=ticket_id, created_at=now,
        )
        db.add(msg)
        db.flush()
        db.add(Delivery(
            message_id=msg.id, channel=data["channel"], idempotency_key=f"deliver:{msg.id}",
            status="pending", attempts=0, created_at=now, updated_at=now,
        ))
    db.add(Event(
        conversation_id=data["conversation_id"], request_id=rid, ticket_id=ticket_id,
        type=event_type, payload={"rule": decision.rule, "branch": decision.branch, "ticket_reused": ticket_reused, "reason": handoff_reason},
        created_at=now,
    ))
    db.execute(
        update(Conversation)
        .where(Conversation.id == data["conversation_id"])
        .values(status=conv_status, last_message_at=now)
    )

    result: dict[str, Any] = {
        "classification": {
            "category": resp.category,
            "subcategory": resp.subcategory,
            "complexity": resp.complexity,
            "priority": decision.priority,
        } if resp else None,
        "reply": {"text": text_out} if msg else None,
        "reply_message_id": msg.id if msg else None,
        "sources": citeable_sources(sources) if source_version else [],
        "knowledge_version": source_version,
        "handoff_reason": handoff_reason,
        "ticket_id": ticket_id,
        "clarify_question": text_out if decision.branch == "clarify" else None,
        "escalation_reason": escalation_reason,
    }

    req = db.get(Request, rid)
    req.status = "done"
    req.decision = decision.branch
    req.result = result
    req.lease_until = None
    req.updated_at = now

    if msg is not None:
        emit(db, {
            "type": "message.created", "client_id": data["client_id"],
            "conversation_id": data["conversation_id"], "message_id": msg.id,
            "request_id": rid, "author": "agent",
        })
    emit(db, {
        "type": "request.updated", "client_id": data["client_id"],
        "conversation_id": data["conversation_id"], "request_id": rid,
        "status": "done", "decision": decision.branch,
    })  # result не кладём: лимит pg_notify 8000 байт, полный результат добавляет рассылка из базы


# ---------- цикл ----------

def _run_periodic(name: str, task: Callable[[], int], next_at: float, interval: float) -> float:
    now = time.monotonic()
    if now < next_at:
        return next_at
    try:
        task()
    except Exception:
        log.exception("%s failed; will retry on the next interval", name)
    return time.monotonic() + interval


def run_maintenance(stop: StopSignal, name: str, task: Callable[[], int], interval: float) -> None:
    next_at = 0.0
    while not stop.is_set():
        next_at = _run_periodic(name, task, next_at, interval)
        stop.wait(max(0, next_at - time.monotonic()))


def run_forever() -> None:
    agent = AgentClient()
    crm = CrmClient()
    stop = StopSignal()
    maintenance = [
        Thread(target=run_maintenance, args=(stop, name, task, interval), name=name, daemon=True)
        for name, task, interval in (
            ("delivery", deliver_batch, DELIVERY_POLL_S),
            ("sla-sweep", sweep, SLA_SWEEP_S),
        )
    ]
    for thread in maintenance:
        thread.start()
    log.info("worker started")
    try:
        while True:
            try:
                claim = claim_one()
            except Exception:
                log.exception("could not claim a request")
                time.sleep(WORKER_POLL_S)
                continue
            if claim is None:
                time.sleep(WORKER_POLL_S)
                continue
            try:
                process(claim, agent, crm)
            except Exception:
                log.exception("request %s failed, lease will expire", claim.request_id)
    finally:
        stop.set()
        for thread in maintenance:
            thread.join(timeout=5)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run_forever()
