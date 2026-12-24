from types import SimpleNamespace

import pytest

from app.pipeline.contract import AgentRequest
from app.models import Request
from app.pipeline.worker import _agent_payload, _load


def test_worker_payload_matches_documented_request_model():
    """Реальный запрос воркера обязан проходить через модель, которую читает ML-инженер."""
    data = {
        "request_id": "REQ_1", "conversation_id": "conv_1", "channel": "email", "text": "см. вложение",
        "attachments_meta": [{"filename": "a.pdf", "mime_type": "application/pdf", "size_bytes": 5,
                              "source": "email_attachment", "checksum": None, "content_available": False}],
        "history": [{"author": "client", "text": "привет"}, {"author": "agent", "text": "здравствуйте"}],
    }
    crm = SimpleNamespace(client_segment="premium", tenure_months=10, active_products=("debit_card",))
    parsed = AgentRequest.model_validate(_agent_payload(data, crm))
    assert parsed.client.segment == "premium" and len(parsed.attachments_meta) == 1


def test_payload_without_crm_has_no_client():
    data = {"request_id": "R", "conversation_id": "c", "channel": "web_chat", "text": "привет", "history": []}
    assert AgentRequest.model_validate(_agent_payload(data, None)).client is None


@pytest.mark.parametrize(("last_author", "previous_decision", "is_clarification_reply"), [
    ("agent", "clarify", True),
    ("operator", "clarify", False),
    ("client", "clarify", False),
    ("agent", "auto", False),
])
def test_worker_loads_every_previous_message_in_chronological_order(last_author, previous_decision, is_clarification_reply):
    history = [SimpleNamespace(id=f"msg-{i}", author="client" if i % 2 == 0 else "agent", text=f"Сообщение {i}")
               for i in range(14)]
    history[-1].author = last_author
    current = SimpleNamespace(id="latest", author="client", text="Уточнение", created_at=1, attachments_meta=[])
    request = SimpleNamespace(request_id="R", conversation_id="c", message_id=current.id, client_id="client",
                              channel="web_chat", created_at=1)

    class Session:
        def get(self, model, key):
            return request if model is Request else current

        def scalars(self, statement):
            sql = str(statement)
            assert "LIMIT" not in sql.upper()
            assert "ORDER BY messages.created_at, messages.id" in sql
            return SimpleNamespace(all=lambda: [*history, current])

        def scalar(self, statement):
            return previous_decision

    data = _load(Session(), request.request_id)
    parsed = AgentRequest.model_validate(_agent_payload(data, None))
    assert [item.text for item in parsed.history] == [message.text for message in history]
    assert parsed.text == current.text
    assert parsed.is_clarification_reply is is_clarification_reply
    assert data["repeat_clarify"] is is_clarification_reply
