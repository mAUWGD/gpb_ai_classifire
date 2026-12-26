"""Backend job ownership, delivery retries and SLA against PostgreSQL."""

from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app import sla
from app.models import Delivery, Event, Message, Request, Ticket, Trace, utcnow
from app.pipeline import delivery, worker
from app.pipeline.policy import Decision

CLIENT = {"X-Client-Id": "CLIENT-A"}
OPERATOR = {"Authorization": "Bearer test-operator"}
ESCALATION = Decision("escalated", "test_handoff", "normal", "test_reason")


def submit(http, text, conversation=None):
    path = f"/v1/conversations/{conversation}/messages" if conversation else "/v1/requests"
    response = http.post(path, headers=CLIENT, json={"channel": "web_chat", "text": text})
    assert response.status_code == 202
    return response.json()


def complete(sessions, request_id, attempt=None):
    with sessions.begin() as db:
        worker._execute(db, worker._load(db, request_id), ESCALATION, None, None, False, 0, 0, attempt=attempt)


def test_expired_worker_cannot_publish_after_another_worker_reclaims(backend):
    http, sessions = backend
    first = submit(http, "Первый вопрос")
    next_request = submit(http, "Следующий вопрос", first["conversation_id"])
    request_id = first["request_id"]

    old_claim = worker.claim_one()
    assert (old_claim.request_id, old_claim.attempts) == (request_id, 1)
    assert worker.claim_one() is None

    with sessions.begin() as db:
        db.get(Request, request_id).lease_until = utcnow() - timedelta(seconds=1)

    new_claim = worker.claim_one()
    assert (new_claim.request_id, new_claim.attempts) == (request_id, 2)
    complete(sessions, request_id, old_claim.attempts)

    with sessions() as db:
        assert db.get(Request, request_id).status == "processing"
        assert db.scalar(select(func.count(Trace.id))) == 0
        assert db.scalar(select(func.count(Message.id)).where(Message.author == "agent")) == 0

    complete(sessions, request_id, new_claim.attempts)
    complete(sessions, request_id, old_claim.attempts)
    assert worker.claim_one().request_id == next_request["request_id"]

    with sessions() as db:
        assert db.get(Request, request_id).status == "done"
        assert db.scalar(select(func.count(Ticket.id))) == 1
        assert db.scalar(select(func.count(Message.id)).where(Message.author == "agent")) == 1
        assert db.scalar(select(func.count(Delivery.id))) == 1


@pytest.mark.parametrize("recover", [True, False], ids=["recovers", "exhausted"])
def test_delivery_reuses_key_observes_backoff_and_records_outcome(backend, monkeypatch, recover):
    http, sessions = backend
    accepted = submit(http, "Запрос для тестовой доставки")
    complete(sessions, accepted["request_id"])
    keys = []

    def gateway(_http, job, _message, _conversation):
        keys.append(job.idempotency_key)
        if len(keys) == 1 or not recover:
            raise delivery.GatewayError("temporary gateway error")

    monkeypatch.setattr(delivery, "send_to_channel", gateway)
    monkeypatch.setattr(delivery, "DELIVERY_WEBHOOK_URL", "https://adapter.test")
    monkeypatch.setattr(delivery, "DELIVERY_WEBHOOK_CHANNELS", {"web_chat"})
    assert delivery.deliver_batch() == 0
    assert delivery.deliver_batch() == 0
    assert len(keys) == 1

    attempts = 2 if recover else delivery.MAX_DELIVERY_ATTEMPTS
    for _ in range(1, attempts):
        with sessions.begin() as db:
            db.scalar(select(Delivery)).updated_at = utcnow() - timedelta(seconds=6)
        delivery.deliver_batch()

    assert delivery.deliver_batch() == 0
    assert keys == [keys[0]] * attempts
    with sessions() as db:
        job = db.scalar(select(Delivery))
        assert job.attempts == attempts
        assert job.status == ("sent" if recover else "failed")
        assert job.last_error == (None if recover else "temporary gateway error")
        expected_event = "delivered" if recover else "delivery_failed"
        event = db.scalar(select(Event).where(Event.type == expected_event))
        assert event.payload == {"delivery_id": job.id, "attempts": attempts, "simulated": False}


def test_sla_marks_expired_operator_ticket_once_and_skips_customer_wait(backend):
    http, sessions = backend
    first = submit(http, "Первый тикет")
    waiting = submit(http, "Второй тикет")
    complete(sessions, first["request_id"])
    complete(sessions, waiting["request_id"])
    with sessions.begin() as db:
        first_ticket = db.scalar(select(Ticket).where(Ticket.request_id == first["request_id"]))
        waiting_ticket = db.scalar(select(Ticket).where(Ticket.request_id == waiting["request_id"]))
        first_id, waiting_id = first_ticket.id, waiting_ticket.id
        first_ticket.sla_due_at = waiting_ticket.sla_due_at = utcnow() - timedelta(seconds=10)
    response = http.post(f"/v1/tickets/{waiting_id}/status", headers=OPERATOR, json={"status": "awaiting_client"})
    assert response.status_code == 200

    assert sla.sweep() == 1
    assert sla.sweep() == 0
    with sessions() as db:
        marked = db.get(Ticket, first_id)
        assert marked.priority == "high"
        assert marked.sla_breached_at is not None
        assert db.get(Ticket, waiting_id).sla_breached_at is None
        assert db.scalar(select(func.count(Event.id)).where(Event.type == "sla_breach")) == 1


def test_active_ticket_followup_skips_agent_and_does_not_send_new_bot_message(backend):
    http, sessions = backend
    first = submit(http, "Нужен оператор")
    complete(sessions, first["request_id"])
    with sessions() as db:
        ticket = db.scalar(select(Ticket).where(Ticket.request_id == first["request_id"]))
        ticket_id = ticket.id
    assert http.post(f"/v1/tickets/{ticket_id}/status", headers=OPERATOR,
                     json={"status": "awaiting_client"}).status_code == 200
    followup = submit(http, "Вот дополнительная информация", first["conversation_id"])

    class NoCalls:
        def process(self, _payload):
            pytest.fail("The agent must not be called for a human-owned conversation")

        def get_context(self, _client_id):
            pytest.fail("CRM is unnecessary for an existing operator ticket")

    worker.process(worker.claim_one(), NoCalls(), NoCalls())
    with sessions() as db:
        req = db.get(Request, followup["request_id"])
        assert req.status == "done" and req.decision == "l2"
        assert req.result["ticket_id"] == ticket_id
        assert req.result["reply"] is None
        assert db.get(Message, req.message_id).ticket_id == ticket_id
        assert db.get(Ticket, ticket_id).status == "awaiting_operator"
        assert db.scalar(select(func.count(Ticket.id))) == 1
        assert db.scalar(select(func.count(Message.id)).where(Message.author == "agent")) == 1
        assert db.scalar(select(func.count(Delivery.id))) == 1
        trace = db.scalar(select(Trace).where(Trace.request_id == req.request_id, Trace.step == "agent"))
        assert trace.output_masked == {"skipped": "active_operator_ticket"}


def test_operator_queue_views_and_sort_are_applied_before_pagination(backend):
    http, sessions = backend
    accepted = [submit(http, f"Тикет {index}") for index in range(4)]
    for item in accepted:
        complete(sessions, item["request_id"])
    with sessions.begin() as db:
        tickets = [db.scalar(select(Ticket).where(Ticket.request_id == item["request_id"])) for item in accepted]
        now = utcnow()
        for index, ticket in enumerate(tickets):
            ticket.created_at = now - timedelta(minutes=10 - index)
            ticket.sla_due_at = now + timedelta(hours=1)
        tickets[0].priority = "low"
        tickets[1].priority = "critical"
        tickets[2].sla_due_at = now - timedelta(seconds=10)
        tickets[3].status = "resolved"
        ids = [ticket.id for ticket in tickets]

    def listed(**params):
        response = http.get("/v1/tickets", headers=OPERATOR, params=params)
        assert response.status_code == 200
        return [item["ticket_id"] for item in response.json()["items"]]

    assert listed(view="active") == [ids[1], ids[0]]
    assert listed(view="overdue") == [ids[2]]
    assert listed(view="resolved") == [ids[3]]
    assert set(listed(view="all")) == set(ids)
    assert listed(view="active", sort="date_asc", limit=1) == [ids[0]]
    assert listed(view="active", sort="date_desc", limit=1) == [ids[1]]
    assert listed(view="active", sort="priority_asc", limit=1) == [ids[0]]
    assert listed(view="active", sort="priority_desc", limit=1, offset=1) == [ids[0]]
