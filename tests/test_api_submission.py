"""API regressions with a fake agent and an optional, disposable PostgreSQL database."""

import os
import json
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app import api, auth, batch_api, client_auth, knowledge_sources
from app.db import get_session
from app.main import app
from app.models import BatchItem, Event, Message, Request, Ticket, Trace
from app.pipeline import delivery, worker
from app.pipeline.contract import AgentResponse
from app.pipeline.policy import Decision


def test_knowledge_links_are_pinned_to_the_version(monkeypatch, tmp_path):
    from test_knowledge_documents import write_docx
    from routing.knowledge_documents import load_knowledge
    path = tmp_path / "kb.docx"
    write_docx(path, [("Cards",), "Tariff"])
    monkeypatch.setattr(knowledge_sources, "KNOWLEDGE_BASE_PATH", str(tmp_path))
    version = knowledge_sources.knowledge_version()
    line = load_knowledge(tmp_path).text.splitlines().index("Tariff") + 1
    ref = f"source/knowledge#L{line}"
    assert "Tariff" in knowledge_sources.citation_text(ref, version)
    assert "kb.docx" in knowledge_sources.citation_text(ref, version)
    assert knowledge_sources.citation_text("../other.docx#L4", version) is None
    write_docx(path, [("Cards",), "Different tariff"])
    assert knowledge_sources.citation_text(ref, version) is None


def test_delivery_passes_key_and_masks_outgoing_text(monkeypatch):
    monkeypatch.setattr(delivery, "DELIVERY_WEBHOOK_URL", "https://adapter.example/deliver")
    monkeypatch.setattr(delivery, "DELIVERY_WEBHOOK_TOKEN", "test-token")

    def receive(request):
        assert request.headers["Idempotency-Key"] == "deliver:msg"
        assert request.headers["Authorization"] == "Bearer test-token"
        assert b"private@example.net" not in request.content
        assert json.loads(request.content)["external_thread_id"] == "mail-12"
        return httpx.Response(202)

    with httpx.Client(transport=httpx.MockTransport(receive)) as http:
        delivery.send_to_channel(
            http,
            SimpleNamespace(channel="email", idempotency_key="deliver:msg"),
            SimpleNamespace(id="msg", author="agent", text="Contact private@example.net"),
            SimpleNamespace(id="conv", client_id="client", external_thread_id="mail-12"),
        )


def test_periodic_tasks_run_and_recover_after_errors(monkeypatch):
    time = iter([1.0, 2.0, 3.0, 6.0, 7.0])
    monkeypatch.setattr(worker.time, "monotonic", lambda: next(time))
    calls = []

    def work():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("temporary failure")
        return 1

    next_at = worker._run_periodic("maintenance", work, 0.0, 4.0)
    assert next_at == 6.0
    assert worker._run_periodic("maintenance", work, next_at, 4.0) == next_at
    assert worker._run_periodic("maintenance", work, next_at, 4.0) == 11.0
    assert len(calls) == 2


@pytest.fixture
def api_database(monkeypatch):
    dsn = os.getenv("TEST_API_DATABASE_URL")
    if not dsn:
        pytest.skip("set TEST_API_DATABASE_URL to a disposable PostgreSQL initialized with db/init")
    engine = create_engine(dsn)

    def session():
        with Session(engine, expire_on_commit=False) as db:
            yield db

    monkeypatch.setattr(client_auth, "DEMO_MODE", True)
    monkeypatch.setattr(client_auth, "DEMO_TRUST_CLIENT_HEADER", True)
    monkeypatch.setattr(api, "INTEGRATION_TOKEN", "integration-test")
    monkeypatch.setattr(batch_api, "BATCH_TOKEN", "batch-test")
    monkeypatch.setitem(auth._STATIC_TOKENS, "operator-test", {"role": "operator_l2", "name": "test"})
    monkeypatch.setitem(app.dependency_overrides, get_session, session)
    yield TestClient(app), engine
    engine.dispose()


def finish(engine, request_id, decision):
    response = AgentResponse.model_validate({
        "category": "cards", "subcategory": "card_status", "complexity": "simple",
        "priority": "normal", "intents": ["card_status"], "confidence": 0.99, "tone": "neutral",
        "summary": "Test request", "reply": {"text": "Contact private@example.net",
                                             "sources": ["source/knowledge#L26"], "grounding": 1},
        "versions": {"model": "stub", "prompt": "stub", "taxonomy": "stub"},
    })
    with Session(engine) as db:
        data = worker._load(db, request_id)
        worker._execute(db, data, decision, response, None, True, 1, 1)
        db.commit()


def test_channels_sources_feedback_and_conditional_get(api_database):
    http, engine = api_database
    client_id = f"TEST-{uuid4().hex[:12]}"
    headers = {"X-Integration-Token": "integration-test"}
    payload = {"client_id": client_id, "text": "Question", "external_thread_id": client_id}
    assert http.post("/v1/integrations/requests", json={**payload, "channel": "email"}).status_code == 401
    for channel in ("app_chat", "web_chat", "email", "web_form", "messenger"):
        message = {**payload, "channel": channel, "channel_message_id": channel}
        accepted = http.post("/v1/integrations/requests", json=message, headers=headers).json()
        duplicate = http.post("/v1/integrations/requests", json=message, headers=headers).json()
        assert accepted["request_id"] == duplicate["request_id"]
        with Session(engine) as db:
            assert db.get(Request, accepted["request_id"]).channel == channel

    request_id, conversation_id = accepted["request_id"], accepted["conversation_id"]
    finish(engine, request_id, Decision("auto", "test", "normal"))
    client = {"X-Client-Id": client_id}
    result = http.get(f"/v1/integrations/clients/{client_id}/requests/{request_id}", headers=headers).json()
    assert result["reply"]["text"] == "Contact [email]"
    with Session(engine) as db:
        assert db.scalar(select(Trace.error).where(Trace.request_id == request_id, Trace.step == "context")) == "crm_degraded"

    sources_url = f"/v1/requests/{request_id}/sources/0"
    assert http.get(sources_url, headers=client).status_code == 200
    assert http.get(sources_url, headers={"X-Client-Id": "OTHER"}).status_code == 404

    conversation_url = f"/v1/conversations/{conversation_id}"
    snapshot = http.get(conversation_url, headers=client)
    validator = {**client, "If-None-Match": snapshot.headers["etag"]}
    assert http.get(conversation_url, headers=validator).status_code == 304
    feedback_url = f"/v1/requests/{request_id}/feedback"
    for _ in range(2):
        assert http.post(feedback_url, headers=client, json={"helpful": True}).status_code == 201
    newer = http.get(conversation_url, headers=validator)
    assert newer.status_code == 200
    assert newer.json()["messages"][-1]["feedback"] is True
    with Session(engine) as db:
        assert len(db.scalars(select(Event.id).where(Event.request_id == request_id, Event.type == "feedback")).all()) == 1


def test_operator_reply_replay_and_batch_handoff_reason(api_database):
    http, engine = api_database
    source_id = uuid4().hex
    file = {"file": ("requests.csv", f"request_id,channel,client_id,text\n{source_id},email,TEST-2,Question\n")}
    batch_headers = {"X-Batch-Token": "batch-test"}
    job = http.post("/v1/batch", files=file, headers=batch_headers).json()["job_id"]
    with Session(engine) as db:
        request_id = db.scalar(select(BatchItem.request_id).where(BatchItem.job_id == job))

    finish(engine, request_id, Decision("l2", "specialist", "high", "review_required"))
    export = http.get(f"/v1/batch/{job}/result", headers=batch_headers).json()
    assert export["request_id"] == source_id
    assert export["handoff_reason"] == "review_required"
    with Session(engine) as db:
        ticket_id = db.scalar(select(Ticket.id).where(Ticket.request_id == request_id))
    operator = {"Authorization": "Bearer operator-test"}
    reply_url = f"/v1/tickets/{ticket_id}/reply"
    headers = {**operator, "Idempotency-Key": uuid4().hex}
    body = {"text": "Use private@example.net", "close": True}
    response = http.post(reply_url, headers=headers, json=body)
    assert response.status_code == 202
    assert http.post(reply_url, headers=headers, json=body).json() == response.json()
    assert http.post(reply_url, headers=headers, json={**body, "close": False}).status_code == 409
    assert http.post(reply_url, headers=operator, json=body).status_code == 409

    page = http.get(f"/v1/tickets/{ticket_id}?message_limit=1", headers=operator).json()
    assert page["complexity"] == "simple"
    assert page["messages"][0]["text"] == "Use [email]"
    assert "_reply_idempotency" not in str(page["events"])
    older = http.get(f"/v1/tickets/{ticket_id}?message_limit=1&before_message={page['previous_message']}",
                     headers=operator).json()
    assert older["messages"][0]["id"] != page["messages"][0]["id"]
    with Session(engine) as db:
        assert len(db.scalars(select(Message).where(Message.ticket_id == ticket_id, Message.author == "operator")).all()) == 1
