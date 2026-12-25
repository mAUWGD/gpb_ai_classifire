"""HTTP and WebSocket contracts, independent of external services and ML."""

import hashlib
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from starlette.websockets import WebSocketDisconnect

from app import api, batch_api, client_auth, crm_client, main
from app.models import ClientAccount, ClientSession, Conversation, Event, Message, Request, Ticket, utcnow
from app.pipeline.policy import Decision
from app.pipeline import worker

OWNER = {"X-Client-Id": "CLIENT-A"}
OUTSIDER = {"X-Client-Id": "CLIENT-B"}
OPERATOR = {"Authorization": "Bearer test-operator"}
LEAD = {"Authorization": "Bearer test-lead"}
REQUEST_BODY = {"channel": "web_chat", "text": "Вопрос о счёте"}


def new_request(http, headers=OWNER, body=None):
    response = http.post("/v1/requests", headers=headers, json=body or REQUEST_BODY)
    assert response.status_code == 202
    return response.json()


def new_ticket(http, sessions):
    accepted = new_request(http)
    with sessions.begin() as db:
        data = worker._load(db, accepted["request_id"])
        worker._execute(db, data, Decision("l2", "test_handoff", "normal"), None, None, False, 0, 0)
    with sessions() as db:
        return db.scalar(select(Ticket.id).where(Ticket.request_id == accepted["request_id"]))


def parallel_post(path, headers, json):
    barrier = Barrier(2, timeout=10)

    def post():
        http = TestClient(main.app, base_url="https://testserver")
        try:
            barrier.wait()
            return http.post(path, headers=headers, json=json)
        finally:
            http.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        return list(pool.map(lambda _: post(), range(2)))


def test_readiness_reports_database_failure_without_leaking_dsn(monkeypatch):
    broken = Mock()
    broken.connect.side_effect = OperationalError("SELECT 1", None, ConnectionError("private-db.example"))
    monkeypatch.setattr(main, "engine", broken)
    http = TestClient(main.app)
    assert http.get("/health").status_code == 200
    response = http.get("/ready")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_unavailable"
    assert "private-db.example" not in response.text


def test_unconfigured_tokens_are_rejected_before_database_access(monkeypatch):
    monkeypatch.setattr(batch_api, "BATCH_TOKEN", "")
    monkeypatch.setattr(api, "INTEGRATION_TOKEN", "")
    http = TestClient(main.app)
    assert http.get("/v1/batch/example").status_code == 401
    response = http.post("/v1/integrations/requests", json={**REQUEST_BODY, "client_id": "CLIENT-A"})
    assert response.status_code == 401


def test_crm_retries_one_transport_failure_and_uses_only_get(monkeypatch):
    seen = []
    monkeypatch.setattr(crm_client.time, "sleep", lambda _: None)

    def transport(request):
        seen.append((request.method, request.url.path))
        if len(seen) == 1:
            raise httpx.ReadTimeout("test timeout", request=request)
        return httpx.Response(200, json={
            "client_id": "CLIENT-A", "client_name": "Example", "client_segment": "mass",
            "tenure_months": 8, "active_products": ["card"],
        })

    crm = crm_client.CrmClient(base_url="https://crm.test", transport=httpx.MockTransport(transport))
    try:
        context = crm.get_context("CLIENT-A")
        assert context.client_id == "CLIENT-A"
        assert context.active_products == ("card",)
        assert seen == [("GET", "/crm/v1/clients/CLIENT-A")] * 2
    finally:
        crm.close()


def test_concurrent_intake_saves_one_request_and_one_message(backend):
    http, sessions = backend
    assert http.get("/ready").json() == {"status": "ready"}
    headers = {**OWNER, "Idempotency-Key": "same-request"}
    responses = parallel_post("/v1/requests", headers, REQUEST_BODY)
    assert [response.status_code for response in responses] == [202, 202]
    accepted = responses[0].json()
    assert responses[1].json() == accepted

    with sessions() as db:
        assert db.scalar(select(func.count(Request.request_id))) == 1
        assert db.scalar(select(func.count(Message.id))) == 1
        assert db.scalar(select(func.count(Conversation.id))) == 1

    response = http.post("/v1/requests", headers=headers, json={**REQUEST_BODY, "channel": "email"})
    assert response.status_code == 409
    assert response.json()["error"]["details"]["reason"] == "idempotency_mismatch"


def test_client_cannot_read_or_modify_another_clients_thread(backend):
    http, _ = backend
    accepted = new_request(http)
    path = f"/v1/conversations/{accepted['conversation_id']}"
    status = f"/v1/requests/{accepted['request_id']}"
    snapshot = http.get(path, headers=OWNER)
    assert snapshot.status_code == 200

    assert http.get(path, headers={**OUTSIDER, "If-None-Match": snapshot.headers["etag"]}).status_code == 404
    assert http.get(status, headers=OUTSIDER).status_code == 404
    assert http.post(f"{path}/messages", headers=OUTSIDER, json=REQUEST_BODY).status_code == 404
    assert http.post(f"{status}/feedback", headers=OUTSIDER, json={"helpful": True}).status_code == 404
    assert http.get(path).status_code == 401


def test_operator_permissions_and_concurrent_reply(backend):
    http, sessions = backend
    ticket_id = new_ticket(http, sessions)
    path = f"/v1/tickets/{ticket_id}"
    assert http.get(path, headers=OWNER).status_code == 401
    assert http.post(f"{path}/actions", headers=OPERATOR, json={"action": "refund", "confirmed": True}).status_code == 403
    assert http.post(f"{path}/actions", headers=LEAD, json={"action": "refund"}).status_code == 400

    payload = {"text": "Ответ оператора", "close": True}
    headers = {**OPERATOR, "Idempotency-Key": "same-reply"}
    responses = parallel_post(f"{path}/reply", headers, payload)
    assert [response.status_code for response in responses] == [202, 202]
    assert responses[0].json() == responses[1].json()

    with sessions() as db:
        assert db.get(Ticket, ticket_id).status == "resolved"
        assert db.scalar(select(func.count(Message.id)).where(
            Message.ticket_id == ticket_id, Message.author == "operator"
        )) == 1
        assert db.scalar(select(func.count(Event.id)).where(
            Event.ticket_id == ticket_id, Event.type == "operator_reply"
        )) == 1


@pytest.fixture
def local_login(backend, monkeypatch):
    http, sessions = backend
    password = "test-password-only"
    salt = bytes(range(16))
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**17, r=8, p=1, dklen=32, maxmem=256 * 1024**2)
    monkeypatch.setattr(client_auth, "CLIENT_PASSWORD_HASH", f"{salt.hex()}:{digest.hex()}")
    monkeypatch.setattr(client_auth, "CLIENT_SESSION_SECURE", True)
    monkeypatch.setattr(client_auth, "DEMO_TRUST_CLIENT_HEADER", False)
    return http, sessions, {"client_id": client_auth.CLIENT_ID, "password": password}


def test_session_cookie_is_secure_and_logout_revokes_it(local_login):
    http, sessions, credentials = local_login
    assert http.get("/v1/auth/me", headers=OWNER).status_code == 401
    assert http.post("/v1/auth/login", json={**credentials, "password": "wrong"}).status_code == 401
    assert http.post("/v1/auth/login", headers={"Origin": "https://other.test"}, json=credentials).status_code == 403

    check = http.post("/v1/auth/login", headers={"Origin": "https://testserver"}, json=credentials)
    assert check.status_code == 200
    cookie = check.headers["set-cookie"].lower()
    assert all(flag in cookie for flag in ("httponly", "secure", "samesite=strict", "path=/v1"))
    token = http.cookies.get(client_auth.SESSION_COOKIE)
    replay = {"Cookie": f"{client_auth.SESSION_COOKIE}={token}"}
    digest = hashlib.sha256(token.encode()).hexdigest()
    with sessions() as db:
        assert db.get(ClientSession, digest).client_id == credentials["client_id"]
        assert db.get(ClientSession, token) is None

    assert http.get("/v1/auth/me").json() == {"client_id": credentials["client_id"]}
    assert http.post("/v1/auth/logout").status_code == 200
    assert http.get("/v1/auth/me", headers=replay).status_code == 401
    with sessions() as db:
        assert db.get(ClientSession, digest) is None


def test_registration_persists_account_and_isolates_threads(backend):
    http, sessions = backend
    body = {"name": "Тестовый Клиент", "email": "Client@Example.test", "password": "unique-password-123"}

    assert http.post("/v1/auth/register", json={**body, "password": "short"}).status_code == 400
    assert http.post("/v1/auth/register", json={**body, "email": "invalid"}).status_code == 400
    assert http.post("/v1/auth/register", json=body, headers={"Origin": "https://other.test"}).status_code == 403
    response = http.post("/v1/auth/register", json=body)
    assert response.status_code == 201
    profile = response.json()
    client_id = profile["client_id"]
    assert client_id.startswith(client_auth.REGISTERED_PREFIX)
    assert profile["email"] == "client@example.test"
    assert profile["name"] == body["name"]
    assert "password_hash" not in profile
    assert http.get("/v1/auth/me").json() == profile
    with sessions() as db:
        account = db.get(ClientAccount, client_id)
        assert account is not None
        assert account.password_hash != body["password"]
        assert client_auth._password_matches(body["password"], account.password_hash)
    own = new_request(http, {})
    assert http.post("/v1/auth/register", json={**body, "email": "client@example.test"}).status_code == 409
    assert http.get("/v1/auth/me").json() == profile
    assert http.post("/v1/auth/logout").status_code == 200
    assert http.get("/v1/auth/me", headers={"X-Client-Id": client_id}).status_code == 401
    assert http.post("/v1/auth/login", json={"client_id": profile["email"], "password": "wrong"}).status_code == 401
    second = http.post("/v1/auth/register", json={**body, "email": "second@example.test"})
    assert second.status_code == 201
    assert second.json()["client_id"] != client_id
    assert http.get(f"/v1/conversations/{own['conversation_id']}").status_code == 404
    assert http.post("/v1/auth/login", json={"client_id": body["email"], "password": body["password"]}).json() == profile
    assert http.get(f"/v1/conversations/{own['conversation_id']}").status_code == 200
    assert http.post("/v1/auth/login", json={"client_id": client_id, "password": body["password"]}).json() == profile


def test_websocket_rejects_cross_origin_foreign_threads_and_expired_session(local_login):
    http, sessions, credentials = local_login
    # The external adapter owns this separate client and creates a foreign thread.
    foreign = http.post("/v1/integrations/requests", headers={"X-Integration-Token": "test-integration"},
                        json={**REQUEST_BODY, "client_id": "ANOTHER-CLIENT"}).json()

    login = http.post("/v1/auth/login", json=credentials)
    assert login.status_code == 200
    token = http.cookies.get(client_auth.SESSION_COOKIE)
    cookie = {"Cookie": f"{client_auth.SESSION_COOKIE}={token}"}
    own = new_request(http, {})
    with pytest.raises(WebSocketDisconnect) as rejected:
        with http.websocket_connect("wss://testserver/v1/ws", headers={**cookie, "Origin": "https://other.test"}):
            pytest.fail("foreign origin was accepted")
    assert rejected.value.code == 1008

    with http.websocket_connect("wss://testserver/v1/ws", headers={**cookie, "Origin": "https://testserver"}) as socket:
        socket.send_json({"type": "subscribe", "conversation_id": foreign["conversation_id"]})
        assert socket.receive_json() == {"type": "error", "code": "not_found"}
        socket.send_json({"type": "subscribe", "conversation_id": own["conversation_id"]})
        snapshot = socket.receive_json()
        assert snapshot["type"] == "snapshot"
        assert snapshot["conversation_id"] == own["conversation_id"]
        assert snapshot["messages"][0]["text"] == REQUEST_BODY["text"]

        with sessions.begin() as db:
            db.get(ClientSession, hashlib.sha256(token.encode()).hexdigest()).expires_at = utcnow() - timedelta(seconds=1)
        socket.send_json({"type": "ping"})
        with pytest.raises(WebSocketDisconnect) as disconnected:
            socket.receive_json()
        assert disconnected.value.code == 1008


def test_jsonl_batch_replay_and_result_availability(backend):
    http, sessions = backend
    payload = b'{"request_id":"row-1","channel":"email","client_id":"A","text":"Hello","gold_answer":"ignored"}\n'
    upload = {"file": ("requests.jsonl", payload, "application/x-ndjson")}
    headers = {"X-Batch-Token": "test-batch"}

    first = http.post("/v1/batch", files=upload, headers=headers)
    repeated = http.post("/v1/batch", files=upload, headers=headers)
    assert first.status_code == repeated.status_code == 202
    result_path = f"/v1/batch/{first.json()['job_id']}/result"
    assert first.json() == repeated.json()
    assert http.get(result_path, headers=headers).status_code == 409
    assert http.get(result_path, headers=OWNER).status_code == 401

    with sessions.begin() as db:
        assert db.scalar(select(func.count(Request.request_id))) == 1
        request_id = db.scalar(select(Request.request_id))
        assert db.scalar(select(Message.text)) == "Hello"
        worker._execute(db, worker._load(db, request_id), Decision("l2", "test_handoff", "normal"),
                        None, None, False, 0, 0)

    export = http.get(result_path, headers=headers)
    assert export.status_code == 200
    row = export.json()
    assert row["request_id"] == "row-1"
    assert row["handoff_reason"] == "test_handoff"
    assert "gold_answer" not in row
